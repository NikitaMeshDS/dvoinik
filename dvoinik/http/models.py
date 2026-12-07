"""Strict JSON payloads at the HTTP boundary."""

from pydantic import BaseModel, ConfigDict, StrictBool, StrictFloat, StrictInt, StrictStr


class Body(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Login(Body):
    username: StrictStr
    password: StrictStr


class Preview(Body):
    population: dict
    n: StrictInt
    seed: StrictInt | None = None
    scenario_key: StrictStr = "custom"
    deposit: StrictBool = False
    scenario: dict | None = None


class Estimate(Body):
    scenario: dict
    n: StrictInt
    concurrency: StrictInt = 16


class Run(Body):
    scenario_key: StrictStr
    scenario: dict
    n: StrictInt = 200
    mock: StrictBool = True
    seed: StrictInt = 42
    concurrency: StrictInt = 16


class Import(Body):
    content: StrictStr


class Compare(Body):
    left_id: StrictStr
    right_id: StrictStr


class Survey(Body):
    csv: StrictStr
    protocol: dict | None = None


class Validation(Survey):
    base_validation: dict | None


class Export(Body):
    format: StrictStr = "json"
    kind: StrictStr = "record"
    preview_id: StrictStr | None = None


class RecordExport(Export):
    record_id: StrictStr


class Insights(Body):
    record_id: StrictStr
    segment: StrictStr = "all"
    baseline_rate: StrictFloat | StrictInt = 0.5
    mde: StrictFloat | StrictInt = 0.1


class Rewrite(Body):
    record_id: StrictStr
    hypothesis_id: StrictStr


class Active(Body):
    active: StrictBool


class SurveyCreate(Body):
    recruitment: StrictStr


class SurveyStart(Body):
    segment: StrictStr
    digital_skill: StrictStr | None = None


class SurveyAnswer(Body):
    decision: StrictInt


class Share(Body):
    username: StrictStr


class AudienceCreate(Body):
    name: StrictStr
    population: dict
    calibration_note: StrictStr = ""
