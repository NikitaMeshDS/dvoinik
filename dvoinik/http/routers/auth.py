"""Auth HTTP routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from ...auth import AuthError
from ...oidc import OIDCError, new_transaction
from ..models import Login
from ..runtime import get_runtime
from ..security import COOKIE, OIDC_COOKIE, get_security, identity

router = APIRouter()


@router.get("/api/session")
def session(
    request: Request, response: Response, runtime=Depends(get_runtime), security=Depends(get_security)
):
    token = request.cookies.get(COOKIE, "")
    try:
        runtime.auth.resolve(token, touch=True)
    except AuthError:
        if runtime.mode != "demo":
            raise
        token = runtime.auth.create_demo_session()
        security.set_cookie(response, token)
    request.state.session_token = token
    return security.session_data(token)


@router.get("/api/public/config")
def public_config(runtime=Depends(get_runtime)):
    return {
        "demo_available": runtime.mode == "demo" or runtime.public_demo,
        "oidc_available": runtime.oidc is not None,
    }


@router.get("/api/oidc/start")
def oidc_start(runtime=Depends(get_runtime), security=Depends(get_security)):
    if runtime.oidc is None:
        raise HTTPException(404, "Корпоративный вход не настроен.")
    transaction, state, verifier, challenge, nonce = new_transaction()
    runtime.auth.begin_oidc(transaction, state, verifier, nonce)
    try:
        target = runtime.oidc.authorization_url(state, challenge, nonce)
    except OIDCError as exc:
        raise HTTPException(503, str(exc)) from exc
    response = RedirectResponse(target, status_code=307)
    response.set_cookie(
        OIDC_COOKIE,
        transaction,
        max_age=600,
        secure=security.https_only,
        httponly=True,
        samesite="lax",
        path="/api/oidc",
    )
    return response


@router.get("/api/oidc/callback")
def oidc_callback(
    request: Request,
    code: str = "",
    state: str = "",
    runtime=Depends(get_runtime),
    security=Depends(get_security),
):
    if runtime.oidc is None:
        raise HTTPException(404, "Корпоративный вход не настроен.")
    transaction = request.cookies.get(OIDC_COOKIE, "")
    verifier, nonce_hash = runtime.auth.consume_oidc(transaction, state)
    try:
        username = runtime.oidc.complete(code, verifier, nonce_hash)
        token = runtime.auth.external_login(username)
    except OIDCError as exc:
        raise HTTPException(
            401, "Вход через SSO не подтверждён. Начните заново или обратитесь к администратору."
        ) from exc
    previous = request.cookies.get(COOKIE)
    if previous:
        runtime.auth.logout(previous)
        runtime.snapshots.forget(previous)
    response = RedirectResponse("/#/archive", status_code=307)
    security.set_cookie(response, token)
    response.delete_cookie(
        OIDC_COOKIE,
        secure=security.https_only,
        httponly=True,
        samesite="lax",
        path="/api/oidc",
    )
    request.state.session_token = token
    return response


@router.post("/api/demo")
def demo(
    request: Request,
    response: Response,
    runtime=Depends(get_runtime),
    security=Depends(get_security),
):
    token = runtime.auth.create_demo_session()
    previous = request.cookies.get(COOKIE)
    if previous:
        runtime.auth.logout(previous)
        runtime.snapshots.forget(previous)
    security.set_cookie(response, token)
    request.state.session_token = token
    return security.session_data(token)


@router.post("/api/login")
def login(
    body: Login,
    request: Request,
    response: Response,
    runtime=Depends(get_runtime),
    security=Depends(get_security),
):
    if runtime.mode == "demo":
        raise HTTPException(403, "Вход в аккаунт доступен в локальном режиме.")
    token = runtime.auth.login(body.username, body.password)
    previous = request.cookies.get(COOKIE)
    if previous:
        runtime.auth.logout(previous)
        runtime.snapshots.forget(previous)
    security.set_cookie(response, token)
    request.state.session_token = token
    return security.session_data(token)


@router.post("/api/logout")
def logout(
    response: Response, access=Depends(identity), runtime=Depends(get_runtime), security=Depends(get_security)
):
    token, _ = access
    runtime.auth.logout(token)
    runtime.snapshots.forget(token)
    security.clear_cookie(response)
    return {"ok": True}
