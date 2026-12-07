"""Explicit read-only sharing and versioned audience presets."""

import json

import pytest
from fastapi.testclient import TestClient

from dvoinik.api import create_app
from dvoinik.auth import AuthStore
from dvoinik.scenarios import SCENARIOS

PASSWORD = "test-password-long"


@pytest.fixture
def app(tmp_path):
    path = tmp_path / "collaboration.sqlite3"
    auth = AuthStore(path)
    for username, role in (
        ("alice", "analyst"),
        ("bob", "analyst"),
        ("manager", "manager"),
        ("admin", "admin"),
    ):
        auth.create_user(username, username.title(), PASSWORD, role)
    application = create_app(path, mode="local")
    yield application
    application.state.jobs.close()


def login(app, username):
    client = TestClient(app, base_url="http://127.0.0.1")
    response = client.post("/api/login", json={"username": username, "password": PASSWORD})
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


def persisted(client):
    sample = client.get("/api/sample/student_card").json()
    return client.post("/api/import", json={"content": json.dumps(sample)}).json()


def test_owner_shares_one_record_for_read_compare_and_export(app):
    owner, manager, other, admin = (
        login(app, "alice"),
        login(app, "manager"),
        login(app, "bob"),
        login(app, "admin"),
    )
    record = persisted(owner)
    assert other.get(f"/api/experiments/{record['id']}").status_code == 404
    assert admin.get(f"/api/experiments/{record['id']}").status_code == 404

    granted = owner.post(f"/api/experiments/{record['id']}/shares", json={"username": "manager"})
    assert granted.status_code == 200, granted.text
    assert granted.json()["shared_with"][0]["role"] == "manager"
    records = manager.get("/api/experiments").json()["records"]
    assert [item["id"] for item in records] == [record["id"]]
    assert records[0]["access"] == "read"
    assert manager.get(f"/api/experiments/{record['id']}").json()["access"] == "read"
    assert (
        manager.post("/api/insights", json={"record_id": record["id"], "segment": "all"}).status_code == 200
    )
    exported = manager.post(
        "/api/export", json={"record_id": record["id"], "format": "html", "kind": "summary"}
    )
    assert exported.status_code == 200, exported.text
    download = manager.get(exported.json()["url"])
    assert download.status_code == 200
    assert "Паспорт исследования" in download.text

    # A manager cannot create, mutate, share or launch even with a valid CSRF token.
    assert manager.post("/api/import", json={"content": json.dumps(record)}).status_code == 403
    assert (
        manager.post(
            "/api/runs",
            json={"scenario_key": "student_card", "scenario": SCENARIOS["student_card"]},
        ).status_code
        == 403
    )
    assert (
        manager.post(f"/api/experiments/{record['id']}/surveys", json={"recruitment": "Набор"}).status_code
        == 403
    )
    assert (
        manager.post(f"/api/experiments/{record['id']}/shares", json={"username": "bob"}).status_code == 403
    )
    assert other.get("/api/experiments").json()["records"] == []

    revoked = owner.delete(f"/api/experiments/{record['id']}/shares/{granted.json()['shared_with'][0]['id']}")
    assert revoked.json() == {"shared_with": []}
    assert manager.get("/api/experiments").json()["records"] == []
    assert manager.get(f"/api/experiments/{record['id']}").status_code == 404


def test_shared_analyst_cannot_turn_read_access_into_writes(app):
    owner, reader = login(app, "alice"), login(app, "bob")
    record = persisted(owner)
    owner.post(f"/api/experiments/{record['id']}/shares", json={"username": "bob"})
    assert reader.get(f"/api/experiments/{record['id']}").json()["access"] == "read"
    assert (
        reader.post(
            f"/api/experiments/{record['id']}/surveys",
            json={"recruitment": "Попытка создать опрос"},
        ).status_code
        == 403
    )
    assert (
        reader.post(f"/api/experiments/{record['id']}/shares", json={"username": "manager"}).status_code
        == 403
    )
    assert (
        reader.put(
            f"/api/experiments/{record['id']}/validation",
            json={"csv": "segment,variant,decision\nstudent_msk,A,1\n", "base_validation": None},
        ).status_code
        == 403
    )


def test_audience_presets_are_normalized_versioned_and_private(app):
    owner, other, manager = login(app, "alice"), login(app, "bob"), login(app, "manager")
    first = owner.post(
        "/api/audiences",
        json={
            "name": "Студенты: пилот",
            "population": {"student_msk": 2, "student_reg": 1},
            "calibration_note": "Экспертное допущение для первого пилота",
        },
    )
    assert first.status_code == 201, first.text
    assert first.json()["population"] == {"student_msk": 2 / 3, "student_reg": 1 / 3}
    assert first.json()["calibration_status"] == "researcher_note"
    second = owner.post(
        "/api/audiences",
        json={"name": "Студенты: пилот", "population": {"student_msk": 1}},
    ).json()
    assert (first.json()["version"], second["version"]) == (1, 2)
    assert len(owner.get("/api/audiences").json()["audiences"]) == 2
    assert other.get("/api/audiences").json()["audiences"] == []
    assert (
        owner.post("/api/audiences", json={"name": "Неверная", "population": {"unknown": 1}}).status_code
        == 422
    )
    assert (
        manager.post("/api/audiences", json={"name": "Нельзя", "population": {"student_msk": 1}}).status_code
        == 403
    )
