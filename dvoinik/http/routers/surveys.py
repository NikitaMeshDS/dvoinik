"""Owner-managed and respondent-only routes for interactive live surveys."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from ...surveys import respondent_cookie
from ..models import Active, SurveyAnswer, SurveyCreate, SurveyStart
from ..runtime import get_runtime
from ..security import get_security, identity

router = APIRouter()


@router.get("/api/experiments/{record_id}/surveys")
def surveys(record_id: str, access=Depends(identity), runtime=Depends(get_runtime)):
    runtime.accessible(access[0], record_id)
    return {"surveys": runtime.surveys.owner_list(access[0], record_id)}


@router.post("/api/experiments/{record_id}/surveys", status_code=201)
def create_survey(
    record_id: str,
    body: SurveyCreate,
    access=Depends(identity),
    runtime=Depends(get_runtime),
):
    record = runtime.owned(access[0], record_id)
    return runtime.surveys.create(access[0], record, body.recruitment)


@router.put("/api/experiments/{record_id}/surveys/{survey_id}")
def survey_status(
    record_id: str,
    survey_id: str,
    body: Active,
    access=Depends(identity),
    runtime=Depends(get_runtime),
):
    runtime.accessible(access[0], record_id)
    return runtime.surveys.set_status(access[0], record_id, survey_id, body.active)


@router.post("/api/experiments/{record_id}/surveys/{survey_id}/sync")
def sync_survey(
    record_id: str,
    survey_id: str,
    access=Depends(identity),
    runtime=Depends(get_runtime),
):
    runtime.accessible(access[0], record_id)
    return runtime.surveys.sync(access[0], record_id, survey_id)


@router.get("/api/public/surveys/{token}")
def public_survey(token: str, request: Request, runtime=Depends(get_runtime)):
    return runtime.surveys.public(token, request.cookies.get(respondent_cookie(token)))


@router.post("/api/public/surveys/{token}/start")
def start_survey(
    token: str,
    body: SurveyStart,
    request: Request,
    response: Response,
    runtime=Depends(get_runtime),
    security=Depends(get_security),
):
    participant, participant_token = runtime.surveys.start(
        token,
        request.cookies.get(respondent_cookie(token)),
        body.segment.strip(),
        body.digital_skill.strip() if body.digital_skill else None,
    )
    if participant_token:
        response.set_cookie(
            respondent_cookie(token),
            participant_token,
            max_age=30 * 24 * 3600,
            secure=security.https_only,
            httponly=True,
            samesite="strict",
            path="/api/public/surveys",
        )
    return {"participant": participant}


@router.post("/api/public/surveys/{token}/answer")
def answer_survey(
    token: str,
    body: SurveyAnswer,
    request: Request,
    runtime=Depends(get_runtime),
):
    participant = runtime.surveys.answer(token, request.cookies.get(respondent_cookie(token)), body.decision)
    return {"participant": participant}
