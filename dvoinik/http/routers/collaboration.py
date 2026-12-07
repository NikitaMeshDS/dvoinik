"""Explicit record sharing and private, versioned audience presets."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ...auth import AuthError
from ..models import AudienceCreate, Share
from ..runtime import get_runtime
from ..security import identity

router = APIRouter()


def _sharing_error(exc):
    if str(exc) == "Эксперимент недоступен в этом рабочем пространстве.":
        return HTTPException(404, str(exc))
    return ValueError(str(exc))


@router.get("/api/experiments/{record_id}/shares")
def shares(record_id: str, access=Depends(identity), runtime=Depends(get_runtime)):
    runtime.owned(access[0], record_id)
    try:
        return {"shared_with": runtime.auth.shares(access[0], record_id)}
    except AuthError as exc:
        raise _sharing_error(exc) from exc


@router.post("/api/experiments/{record_id}/shares")
def share(record_id: str, body: Share, access=Depends(identity), runtime=Depends(get_runtime)):
    runtime.owned(access[0], record_id)
    try:
        return {"shared_with": runtime.auth.share(access[0], record_id, body.username)}
    except AuthError as exc:
        raise _sharing_error(exc) from exc


@router.delete("/api/experiments/{record_id}/shares/{user_id}")
def unshare(record_id: str, user_id: str, access=Depends(identity), runtime=Depends(get_runtime)):
    runtime.owned(access[0], record_id)
    try:
        return {"shared_with": runtime.auth.unshare(access[0], record_id, user_id)}
    except AuthError as exc:
        raise _sharing_error(exc) from exc


@router.get("/api/audiences")
def audiences(access=Depends(identity), runtime=Depends(get_runtime)):
    if access[1].role == "demo":
        return {"audiences": []}
    return {"audiences": runtime.audiences.list(access[0])}


@router.post("/api/audiences", status_code=201)
def create_audience(body: AudienceCreate, access=Depends(identity), runtime=Depends(get_runtime)):
    if access[1].role == "demo":
        raise HTTPException(403, "В общем демо нельзя сохранять пользовательские аудитории.")
    return runtime.audiences.create(access[0], body.name, body.population, body.calibration_note)
