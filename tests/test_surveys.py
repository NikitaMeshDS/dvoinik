"""End-to-end interactive surveys reuse the existing validation boundary."""

import csv
import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from dvoinik.api import create_app
from dvoinik.auth import AuthStore
from dvoinik.scenarios import SCENARIOS
from dvoinik.surveys import respondent_cookie

PASSWORD = "test-password-long"


@pytest.fixture
def app(tmp_path):
    path = tmp_path / "surveys.sqlite3"
    auth = AuthStore(path)
    auth.create_user("alice", "Alice", PASSWORD)
    auth.create_user("bob", "Bob", PASSWORD)
    application = create_app(path, mode="local")
    yield application
    application.state.jobs.close()


def login(app, username="alice"):
    client = TestClient(app, base_url="http://127.0.0.1")
    response = client.post("/api/login", json={"username": username, "password": PASSWORD})
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


def prepared(client):
    record = client.get("/api/sample/student_card").json()
    response = client.post(
        f"/api/experiments/{record['id']}/surveys",
        json={"recruitment": "Добровольный онлайн-набор по критериям исследования"},
    )
    assert response.status_code == 201, response.text
    return record, response.json()


def test_public_survey_assigns_one_offer_and_syncs_to_existing_validation(app):
    owner = login(app)
    record, survey = prepared(owner)
    token = survey["url"].rsplit("/", 1)[1]
    respondent = TestClient(app, base_url="http://127.0.0.1")

    public = respondent.get(f"/api/public/surveys/{token}")
    assert public.status_code == 200
    assert public.json()["participant"] is None
    assert "variants" not in public.json() and "report" not in public.json()
    assert (
        respondent.post(f"/api/public/surveys/{token}/start", json={"segment": "unknown"}).status_code == 422
    )

    segment = next(iter(record["scenario"]["population"]))
    started = respondent.post(f"/api/public/surveys/{token}/start", json={"segment": segment})
    assert started.status_code == 200, started.text
    participant = started.json()["participant"]
    assert participant["status"] == "assigned"
    assert participant["variant"] in record["scenario"]["variants"]
    assert participant["text"] == record["scenario"]["variants"][participant["variant"]]
    assert respondent.get(f"/api/public/surveys/{token}").json()["participant"] == participant

    # Повторная отправка не меняет первый ответ и не создаёт второго участника.
    assert (
        respondent.post(f"/api/public/surveys/{token}/answer", json={"decision": 1}).json()["participant"][
            "decision"
        ]
        == 1
    )
    completed = respondent.post(f"/api/public/surveys/{token}/answer", json={"decision": 0}).json()[
        "participant"
    ]
    assert completed["status"] == "completed" and completed["decision"] == 1
    resumed = respondent.post(f"/api/public/surveys/{token}/start", json={"segment": segment}).json()[
        "participant"
    ]
    assert resumed["decision"] == 1

    listed = owner.get(f"/api/experiments/{record['id']}/surveys").json()["surveys"]
    assert listed[0]["started"] == listed[0]["answered"] == 1
    synced = owner.post(f"/api/experiments/{record['id']}/surveys/{survey['id']}/sync")
    assert synced.status_code == 200, synced.text
    payload = synced.json()
    rows = list(csv.DictReader(io.StringIO(payload["csv"])))
    assert rows == [{"segment": segment, "variant": participant["variant"], "decision": "1"}]
    assert payload["protocol"]["assignment"] == "random_one"
    assert payload["protocol"]["response_source"] == "human_reported"

    preview = owner.post(
        f"/api/experiments/{record['id']}/validation/preview",
        json={"csv": payload["csv"], "protocol": payload["protocol"]},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["record"]["validation"]["result"]["survey_n"] == 1
    saved = owner.put(
        f"/api/experiments/{record['id']}/validation",
        json={
            "csv": payload["csv"],
            "protocol": payload["protocol"],
            "base_validation": preview.json()["base_validation"],
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["validation"]["protocol"]["assignment"] == "random_one"


def test_survey_is_owner_scoped_closed_and_immutable(app):
    owner, other = login(app), login(app, "bob")
    record, survey = prepared(owner)
    token = survey["url"].rsplit("/", 1)[1]
    respondent = TestClient(app, base_url="http://127.0.0.1")
    segment = next(iter(record["scenario"]["population"]))
    started = respondent.post(f"/api/public/surveys/{token}/start", json={"segment": segment}).json()[
        "participant"
    ]
    original = started["text"]
    record["scenario"]["variants"][started["variant"]] = "Изменено после создания"
    assert respondent.get(f"/api/public/surveys/{token}").json()["participant"]["text"] == original

    assert (
        other.post(
            f"/api/experiments/{record['id']}/surveys",
            json={"recruitment": "Чужой набор"},
        ).status_code
        == 404
    )
    closed = owner.put(
        f"/api/experiments/{record['id']}/surveys/{survey['id']}",
        json={"active": False},
    )
    assert closed.status_code == 200 and closed.json()["status"] == "closed"
    assert respondent.post(f"/api/public/surveys/{token}/answer", json={"decision": 1}).status_code == 422
    fresh = TestClient(app, base_url="http://127.0.0.1")
    assert fresh.post(f"/api/public/surveys/{token}/start", json={"segment": segment}).status_code == 422
    assert fresh.get("/api/public/surveys/not-a-token").status_code == 422


def test_senior_skill_is_collected_before_assignment_and_cannot_leak_to_other_segments(app):
    owner = login(app)
    record = owner.get("/api/sample/senior_deposit").json()
    survey = owner.post(
        f"/api/experiments/{record['id']}/surveys",
        json={"recruitment": "Телефонный набор с последующей онлайн-анкетой"},
    ).json()
    token = survey["url"].rsplit("/", 1)[1]
    respondent = TestClient(app, base_url="http://127.0.0.1")
    metadata = respondent.get(f"/api/public/surveys/{token}").json()
    assert metadata["ask_digital_skill"] is True
    assert (
        respondent.post(
            f"/api/public/surveys/{token}/start",
            json={"segment": "senior", "digital_skill": "expert"},
        ).status_code
        == 422
    )
    started = respondent.post(
        f"/api/public/surveys/{token}/start",
        json={"segment": "senior", "digital_skill": "assisted"},
    ).json()["participant"]
    assert started["digital_skill"] == "assisted"
    respondent.post(f"/api/public/surveys/{token}/answer", json={"decision": 0})
    synced = owner.post(f"/api/experiments/{record['id']}/surveys/{survey['id']}/sync").json()
    assert synced["protocol"]["skill_timing"] == "before_assignment"
    assert list(csv.DictReader(io.StringIO(synced["csv"])))[0]["digital_skill"] == "assisted"


def test_optional_public_demo_is_separate_from_private_workspaces(tmp_path, monkeypatch):
    monkeypatch.delenv("DVOINIK_PUBLIC_DEMO", raising=False)
    plain = create_app(tmp_path / "plain.sqlite3", mode="local")
    with TestClient(plain, base_url="http://127.0.0.1") as client:
        assert client.get("/api/public/config").json() == {"demo_available": False, "oidc_available": False}
        assert client.post("/api/demo").status_code == 401
    plain.state.jobs.close()

    monkeypatch.setenv("DVOINIK_PUBLIC_DEMO", "1")
    path = tmp_path / "shared.sqlite3"
    auth = AuthStore(path)
    auth.create_user("alice", "Alice", PASSWORD)
    application = create_app(path, mode="local")
    private = login(application)
    sample = private.get("/api/sample/student_card").json()
    imported = private.post("/api/import", json={"content": json.dumps(sample)}).json()
    public = TestClient(application, base_url="http://127.0.0.1")
    assert public.get("/api/public/config").json() == {"demo_available": True, "oidc_available": False}
    session = public.post("/api/demo")
    assert session.status_code == 200, session.text
    assert session.json()["user"]["role"] == "demo"
    assert session.json()["default_mock"] is True
    public.headers["X-CSRF-Token"] = session.json()["csrf_token"]
    assert public.get("/api/experiments").json() == {"records": []}
    assert public.get(f"/api/experiments/{imported['id']}").status_code == 404

    key = next(iter(SCENARIOS))
    launched = public.post(
        "/api/runs",
        json={
            "scenario_key": key,
            "scenario": SCENARIOS[key],
            "n": 10,
            "mock": False,
            "seed": 42,
            "concurrency": 2,
        },
    )
    assert launched.status_code == 202
    for _ in range(100):
        job = public.get("/api/runs/" + launched.json()["id"]).json()
        if job["status"] == "completed":
            break
        time.sleep(0.01)
    assert job["record"]["mock"] is True
    application.state.jobs.close()


def test_survey_sync_is_record_bound_and_empty_sync_is_explicit(app):
    owner = login(app)
    record, survey = prepared(owner)
    other_record = owner.post("/api/import", json={"content": json.dumps(record)}).json()

    empty = owner.post(f"/api/experiments/{record['id']}/surveys/{survey['id']}/sync")
    assert empty.status_code == 422
    assert "нет завершённых ответов" in empty.json()["detail"]

    wrong_record_sync = owner.post(f"/api/experiments/{other_record['id']}/surveys/{survey['id']}/sync")
    wrong_record_status = owner.put(
        f"/api/experiments/{other_record['id']}/surveys/{survey['id']}",
        json={"active": False},
    )
    assert wrong_record_sync.status_code == 422
    assert wrong_record_status.status_code == 422
    assert owner.get(f"/api/experiments/{record['id']}/surveys").json()["surveys"][0]["status"] == "open"


def test_respondent_cookies_are_isolated_between_surveys(app):
    owner = login(app)
    first_record, first = prepared(owner)
    second_record = owner.post("/api/import", json={"content": json.dumps(first_record)}).json()
    second = owner.post(
        f"/api/experiments/{second_record['id']}/surveys",
        json={"recruitment": "Второй независимый добровольный набор"},
    ).json()
    first_token = first["url"].rsplit("/", 1)[1]
    second_token = second["url"].rsplit("/", 1)[1]
    respondent = TestClient(app, base_url="http://127.0.0.1")
    segment = next(iter(first_record["scenario"]["population"]))

    first_started = respondent.post(
        f"/api/public/surveys/{first_token}/start", json={"segment": segment}
    ).json()["participant"]
    second_started = respondent.post(
        f"/api/public/surveys/{second_token}/start", json={"segment": segment}
    ).json()["participant"]

    assert respondent_cookie(first_token) in respondent.cookies
    assert respondent_cookie(second_token) in respondent.cookies
    assert respondent.get(f"/api/public/surveys/{first_token}").json()["participant"] == first_started
    assert respondent.get(f"/api/public/surveys/{second_token}").json()["participant"] == second_started
