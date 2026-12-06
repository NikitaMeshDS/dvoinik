"""A real survey export must not fabricate answers or expose model outcomes."""

import copy
import csv
import io
import zipfile

import pytest
from test_api import app as api_fixture
from test_api import completed, login, run, start

app = api_fixture


def export(client, record, kind, format):
    response = client.post("/api/export", json={"record_id": record["id"], "kind": kind, "format": format})
    assert response.status_code == 200, response.text
    return response.json()["url"]


def test_unfilled_template_cannot_be_mistaken_for_real_rejections(app):
    client = login(app)
    record = run(client)["record"]
    template = client.get(export(client, record, "survey-template", "csv")).text
    rows = list(csv.DictReader(io.StringIO(template)))
    assert rows and {row["decision"] for row in rows} == {""}
    preview = client.post(f"/api/experiments/{record['id']}/validation/preview", json={"csv": template})
    assert preview.status_code == 422
    assert client.get(f"/api/experiments/{record['id']}").json().get("validation") is None
    rows[0]["decision"] = "1"
    filled = io.StringIO()
    writer = csv.DictWriter(filled, fieldnames=["segment", "variant", "decision"])
    writer.writeheader()
    writer.writerow(rows[0])
    preview = client.post(
        f"/api/experiments/{record['id']}/validation/preview", json={"csv": filled.getvalue()}
    )
    assert preview.status_code == 200
    assert preview.json()["record"]["validation"]["result"]["survey_n"] == 1


def test_kit_is_portable_safe_and_scoped_to_original_session(app):
    client = login(app)
    from dvoinik.scenarios import SCENARIOS

    scenario = copy.deepcopy(next(iter(SCENARIOS.values())))
    scenario["title"] = 'Тест <img src=x onerror="alert(1)">'
    scenario["question"] = "Открыли бы вы счёт? <script>alert(1)</script>"
    scenario["variants"]["A"] = "Условия <b>без комиссии</b> & без подписки"
    scenario["description"] = "INTERNAL-RESEARCH-STRATEGY"
    result = completed(client, start(client, scenario=scenario).json()["id"])
    record = result["record"]
    url = export(client, record, "survey-kit", "zip")
    assert login(app, "bob").get(url).status_code == 410
    assert login(app).get(url).status_code == 410
    assert client.head(url).status_code == 200
    response = client.get(url)
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        assert set(bundle.namelist()) == {
            *(f"questionnaire-{variant}.html" for variant in scenario["variants"]),
            "responses.csv",
            "README.txt",
            "research-plan.txt",
        }
        html = bundle.read("questionnaire-A.html").decode("utf-8")
        assert scenario["variants"]["B"] not in html
        assert "Открыли бы вы счёт?" in html
        assert "Условия &lt;b&gt;без комиссии&lt;/b&gt; &amp; без подписки" in html
        assert "<script>" not in html and "<img src=x" not in html
        assert "INTERNAL-RESEARCH-STRATEGY" not in html
        assert "confidence_interval" not in html and "conversion" not in html
        assert "<form" not in html and "https://" not in html
        assert "UTF-8" in bundle.read("README.txt").decode("utf-8")
        assert (
            bundle.read("responses.csv").decode("utf-8")
            == client.get(export(client, record, "survey-template", "csv")).text
        )
    assert client.get(url).status_code == 410
    assert client.get(f"/api/experiments/{record['id']}").json() == record


def test_templates_only_include_cells_with_valid_simulation_answers(app):
    client = login(app)
    result = completed(client, start(client, n=1).json()["id"])
    record = result["record"]
    template = client.get(export(client, record, "survey-template", "csv")).text
    rows = list(csv.DictReader(io.StringIO(template)))
    assert len(rows) == len(record["scenario"]["variants"])
    for row in rows:
        assert record["report"][row["variant"]]["segments"][row["segment"]]["n"] > 0


def test_deposit_survey_kit_has_one_form_per_offer_with_the_saved_terms(app):
    from dvoinik.scenarios import SCENARIOS

    client = login(app)
    scenario = {
        **SCENARIOS["senior_deposit"],
        "deposit_minimum_rub": 75_000,
        "variants": {"A": "Открытие в <приложении>", "B": "Открытие в отделении"},
    }
    record = completed(client, start(client, scenario=scenario, n=12).json()["id"])["record"]
    response = client.get(export(client, record, "survey-kit", "zip"))
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        assert set(bundle.namelist()) == {
            "questionnaire-A.html",
            "questionnaire-B.html",
            "digital-skill.html",
            "responses.csv",
            "README.txt",
            "research-plan.txt",
        }
        form_a = bundle.read("questionnaire-A.html").decode("utf-8")
        form_b = bundle.read("questionnaire-B.html").decode("utf-8")
        assert "Открытие в &lt;приложении&gt;" in form_a and "Открытие в отделении" not in form_a
        assert "Открытие в отделении" in form_b and "Открытие в &lt;приложении&gt;" not in form_b
        for form in (form_a, form_b):
            assert "Минимальный взнос — 75 000 ₽." in form
            assert scenario["question"] in form
        guide = bundle.read("README.txt").decode("utf-8")
        assert "Случайно назначьте" in guide and "research-plan.txt" in guide
        plan = bundle.read("research-plan.txt").decode("utf-8")
        assert record["id"] in plan and scenario["question"] in plan
        assert "Минимальный взнос — 75 000 ₽." in plan
        assert all(text in plan for text in scenario["variants"].values())
        for field in ("Решение", "Минимально полезный эффект", "Правило остановки", "Человеко-минуты"):
            assert field in plan
            assert field not in form_a and field not in form_b
        rows = list(csv.DictReader(io.StringIO(bundle.read("responses.csv").decode("utf-8"))))
        assert {(row["segment"], row["variant"], row["decision"]) for row in rows} == {
            ("senior", "A", ""),
            ("senior", "B", ""),
        }
    preview = client.post(
        f"/api/experiments/{record['id']}/validation/preview",
        json={"csv": "segment,variant,decision\nsenior,A,1\nsenior,B,0\n"},
    )
    assert preview.status_code == 200
    assert preview.json()["record"]["validation"]["result"]["survey_n"] == 2


@pytest.mark.parametrize(
    "kind,format", [("survey-kit", "csv"), ("record", "zip"), ("survey-template", "zip")]
)
def test_rejects_invalid_survey_export_combinations(app, kind, format):
    client = login(app)
    record = run(client)["record"]
    assert (
        client.post(
            "/api/export", json={"record_id": record["id"], "kind": kind, "format": format}
        ).status_code
        == 422
    )


def test_senior_skill_survives_preview_and_import_without_changing_parent_totals(app):
    from dvoinik.experiments import load_experiment
    from dvoinik.reporting import export_json
    from dvoinik.scenarios import SCENARIOS

    client = login(app)
    record = completed(client, start(client, scenario=SCENARIOS["senior_deposit"]).json()["id"])["record"]
    kit = client.get(export(client, record, "survey-kit", "zip"))
    with zipfile.ZipFile(io.BytesIO(kit.content)) as bundle:
        skill_form = bundle.read("digital-skill.html").decode()
        assert "Как вы пользуетесь мобильным банком" in skill_form
        assert record["scenario"]["question"] not in skill_form
        for variant in record["scenario"]["variants"]:
            offer_form = bundle.read(f"questionnaire-{variant}.html").decode()
            assert record["scenario"]["question"] in offer_form
            assert "Как вы пользуетесь мобильным банком" not in offer_form
        guide = bundle.read("README.txt").decode()
        assert guide.index("digital-skill.html до назначения варианта") < guide.index("Случайно назначьте")
        template = bundle.read("responses.csv").decode()
        assert "digital_skill" in next(csv.reader(io.StringIO(template)))
    csv_text = (
        "segment,variant,decision,digital_skill\n"
        "senior,A,1,independent\nsenior,A,0,assisted\nsenior,A,1,\n"
        "senior,B,1,assisted\nsenior,B,0,offline\n"
    )
    endpoint = f"/api/experiments/{record['id']}/validation/preview"
    preview = client.post(endpoint, json={"csv": csv_text})
    assert preview.status_code == 200, preview.text
    checked = preview.json()["record"]
    result = checked["validation"]["result"]
    assert result["survey_n"] == 5
    assert result["digital_skill"]["missing"] == {"A": 1, "B": 0}
    assert {
        (row["variant"], row["skill"], row["n"], row["yes"]) for row in result["digital_skill"]["cells"]
    } == {
        ("A", "independent", 1, 1),
        ("A", "assisted", 1, 0),
        ("B", "assisted", 1, 1),
        ("B", "offline", 1, 0),
    }
    assert load_experiment(export_json(checked))["validation"]["result"] == result
    saved = client.put(endpoint.removesuffix("/preview"), json={"csv": csv_text, "base_validation": None})
    assert saved.status_code == 200, saved.text
    reopened = client.get(f"/api/experiments/{record['id']}").json()
    assert reopened["validation"]["result"]["digital_skill"] == result["digital_skill"]
    checked["validation"]["digital_skill_cells"][0]["n"] = 999
    with pytest.raises(ValueError, match="не совпадают"):
        load_experiment(export_json(checked))
    invalid = client.post(endpoint, json={"csv": csv_text.replace("independent", "wrong")})
    assert invalid.status_code == 422 and "digital_skill" in invalid.text


def test_survey_preserves_completely_missing_skill_when_column_is_supplied(app):
    from dvoinik.scenarios import SCENARIOS

    client = login(app)
    record = completed(client, start(client, scenario=SCENARIOS["senior_deposit"]).json()["id"])["record"]
    endpoint = f"/api/experiments/{record['id']}/validation"
    content = "segment,variant,decision,digital_skill\nsenior,A,1,\nsenior,B,0,\n"
    response = client.put(endpoint, json={"csv": content, "base_validation": None})
    assert response.status_code == 200
    reopened = client.get(f"/api/experiments/{record['id']}").json()["validation"]
    assert reopened["result"]["digital_skill"] == {
        "cells": [],
        "missing": {"A": 1, "B": 1},
        "contrasts": [],
    }


@pytest.mark.parametrize(
    "protocol,interval_expected",
    [
        ({"assignment": "random_one", "skill_timing": "before_assignment"}, True),
        ({"assignment": "random_one", "skill_timing": "after_assignment"}, False),
        ({"assignment": "random_one"}, False),
        ({"assignment": "all_variants", "skill_timing": "before_assignment"}, False),
    ],
)
def test_skill_contrast_intervals_require_independent_arms_and_pretreatment_skill(
    app, protocol, interval_expected
):
    from dvoinik.experiments import load_experiment
    from dvoinik.reporting import export_json
    from dvoinik.scenarios import SCENARIOS

    client = login(app)
    record = completed(client, start(client, scenario=SCENARIOS["senior_deposit"]).json()["id"])["record"]
    rows = [
        f"senior,{variant},{int(i < yes)},assisted"
        for variant, yes in [("A", 9), ("B", 3)]
        for i in range(10)
    ]
    rows.append("senior,A,1,offline")
    payload = {"csv": "segment,variant,decision,digital_skill\n" + "\n".join(rows), "protocol": protocol}
    response = client.post(f"/api/experiments/{record['id']}/validation/preview", json=payload)
    assert response.status_code == 200, response.text
    checked = response.json()["record"]
    digital = checked["validation"]["result"]["digital_skill"]
    [contrast] = digital["contrasts"]
    assert contrast["skill"] == "assisted" and contrast["pair"] == ["A", "B"]
    assert contrast["gap_pp"] == pytest.approx(60)
    if interval_expected:
        assert contrast["interval_95_pp"] == pytest.approx([17.05, 80.90], abs=0.01)
    else:
        assert "interval_95_pp" not in contrast
    restored = load_experiment(export_json(checked))["validation"]
    assert restored["protocol"] == {"assignment": protocol["assignment"]}
    assert restored.get("digital_skill_timing") == protocol.get("skill_timing")
    assert restored["result"]["digital_skill"] == digital
    metrics_link = client.post(
        "/api/export",
        json={
            "record_id": record["id"],
            "kind": "validation",
            "format": "json",
            "preview_id": response.json()["preview_id"],
        },
    ).json()["url"]
    metrics = client.get(metrics_link).json()
    assert metrics["digital_skill"] == digital
    assert metrics.get("digital_skill_timing") == protocol.get("skill_timing")

    padded = {**payload, "csv": payload["csv"].replace(",digital_skill\n", ", digital_skill \n", 1)}
    preview = client.post(f"/api/experiments/{record['id']}/validation/preview", json=padded)
    assert preview.status_code == 200
    assert preview.json()["record"]["validation"]["result"]["digital_skill"] == digital

    duplicated = {
        **payload,
        "csv": "segment,variant,decision,digital_skill, digital_skill\nsenior,A,1,independent,assisted\n",
    }
    invalid = client.post(f"/api/experiments/{record['id']}/validation/preview", json=duplicated)
    assert invalid.status_code == 422 and "digital_skill" in invalid.text
