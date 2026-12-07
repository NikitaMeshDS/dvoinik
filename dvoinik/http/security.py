"""Same-origin/session access and uniform HTTP failures."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from dataclasses import asdict
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ..auth import AccessExpired, AuthError
from ..jobs import JobBusy, JobMissing
from ..settings import model_identity
from ..storage import StorageConflict, StorageError
from .runtime import Runtime

COOKIE = "dvoinik_session"
OIDC_COOKIE = "dvoinik_oidc_transaction"
_DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_PUBLIC_ORIGIN = re.compile(rf"https://(?:{_DNS_LABEL}\.)+{_DNS_LABEL}")


class Security:
    """A session binding secret belongs to this app, never to the process."""

    def __init__(self, runtime: Runtime):
        self.runtime = runtime
        https_only = os.getenv("DVOINIK_HTTPS_ONLY", "0")
        if https_only not in {"0", "1"}:
            raise ValueError("DVOINIK_HTTPS_ONLY принимает 0 или 1.")
        self.public_origin = os.getenv("DVOINIK_PUBLIC_ORIGIN", "")
        if self.public_origin and (
            len(self.public_origin) > 261 or not _PUBLIC_ORIGIN.fullmatch(self.public_origin)
        ):
            raise ValueError("DVOINIK_PUBLIC_ORIGIN должен быть HTTPS-адресом домена без порта и пути.")
        self.https_only = https_only == "1" or bool(self.public_origin)
        self.csrf_secret = runtime.auth.csrf_key or secrets.token_bytes(32)

    def csrf(self, token):
        return hmac.new(self.csrf_secret, token.encode(), hashlib.sha256).hexdigest()

    def identity(self, request: Request):
        token = request.cookies.get(COOKIE, "")
        # Polling never prolongs inactivity; all other authenticated interaction does.
        poll = request.method == "GET" and re.fullmatch(r"/api/runs(?:/[^/]+)?", request.url.path)
        user = self.runtime.auth.resolve(token)
        read_only_posts = {
            "/api/logout",
            "/api/insights",
            "/api/compare",
            "/api/compare/export",
            "/api/export",
            "/api/preview",
            "/api/estimate",
        }
        if (
            user.role == "manager"
            and request.method not in {"GET", "HEAD", "OPTIONS"}
            and request.url.path not in read_only_posts
        ):
            raise HTTPException(
                403, "Роль руководителя позволяет только читать, сравнивать и экспортировать."
            )
        supplied = request.headers.get("x-csrf-token", "")
        if request.method in {"GET", "HEAD"} and supplied:
            if not supplied.isascii() or not hmac.compare_digest(supplied, self.csrf(token)):
                raise HTTPException(401, "Сессия в браузере изменена. Обновите страницу.")
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            supplied = request.headers.get("x-csrf-token", "")
            if not supplied.isascii() or not hmac.compare_digest(supplied, self.csrf(token)):
                raise HTTPException(403, "Защита запроса устарела. Обновите страницу.")
        if not poll:
            user = self.runtime.auth.resolve(token, touch=True)
        request.state.session_token = token
        return token, user

    def session_data(self, token):
        user = self.runtime.auth.resolve(token)
        demo = self.runtime.mode == "demo" or user.role == "demo"
        return {
            "user": asdict(user),
            "csrf_token": self.csrf(token),
            "mode": self.runtime.mode,
            "default_mock": demo or os.getenv("DVOINIK_MOCK", "1") == "1",
            "model": model_identity(demo)[0],
        }

    def set_cookie(self, response, token):
        response.set_cookie(COOKIE, token, secure=self.https_only, httponly=True, samesite="strict", path="/")

    def clear_cookie(self, response):
        response.delete_cookie(COOKIE, secure=self.https_only, httponly=True, samesite="strict", path="/")


def access_failure(exc):
    status = 503 if str(exc).startswith("Хранилище доступа недоступно") else 401
    payload = {"detail": str(exc)}
    if status == 503:
        payload["code"] = "access_unavailable"
    return JSONResponse(payload, status_code=status)


def get_security(request: Request) -> Security:
    return request.app.state.security


def identity(request: Request):
    return get_security(request).identity(request)


def install_security(app, security: Security):
    @app.middleware("http")
    async def origin_boundary(request, call_next):
        parsed = urlsplit(str(request.url))
        request_origin = f"{parsed.scheme}://{parsed.netloc}"
        if security.public_origin and request_origin != security.public_origin:
            return JSONResponse({"detail": "Используйте разрешённый HTTPS-адрес сервиса."}, status_code=403)
        if not security.public_origin and parsed.hostname not in {"127.0.0.1", "localhost"}:
            return JSONResponse({"detail": "Сервис доступен только через локальный адрес."}, status_code=403)
        if security.https_only and parsed.scheme != "https":
            return JSONResponse({"detail": "Сервис требует подключение по HTTPS."}, status_code=403)
        if request.url.path.startswith("/api"):
            origin = request.headers.get("origin")
            if origin and origin != request_origin:
                return JSONResponse({"detail": "Запрос с другого сайта запрещён."}, status_code=403)
            oidc_callback = request.method == "GET" and request.url.path == "/api/oidc/callback"
            if not oidc_callback and request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
                return JSONResponse({"detail": "Запрос с другого сайта запрещён."}, status_code=403)
        response = await call_next(request)
        token = getattr(request.state, "session_token", None)
        if token and request.url.path != "/api/logout":
            try:
                security.runtime.auth.resolve(token)
            except AuthError as exc:
                response = access_failure(exc)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; "
            "base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse({"detail": "Проверьте поля запроса и типы значений."}, status_code=422)

    @app.exception_handler(AuthError)
    async def auth_error(request, exc):
        return access_failure(exc)

    @app.exception_handler(AccessExpired)
    async def expired(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=401)

    @app.exception_handler(StorageConflict)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(StorageError)
    async def storage_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.exception_handler(ValueError)
    async def data_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(JobBusy)
    async def busy(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(JobMissing)
    async def missing(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)
