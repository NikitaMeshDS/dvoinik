"""Optional generic OIDC authorization-code flow with PKCE.

No provider is bundled or implied. Existing local accounts remain the source of
identity, role and activation state; OIDC never auto-provisions users.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from .auth import digest

_ALLOWED_ALGORITHMS = {
    "RS256",
    "RS384",
    "RS512",
    "PS256",
    "PS384",
    "PS512",
    "ES256",
    "ES384",
    "ES512",
}
_CLAIM = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")


class OIDCError(ValueError):
    pass


@dataclass(frozen=True)
class OIDCConfig:
    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str
    username_claim: str = "preferred_username"

    @classmethod
    def from_env(cls):
        names = ("DVOINIK_OIDC_ISSUER", "DVOINIK_OIDC_CLIENT_ID", "DVOINIK_OIDC_CLIENT_SECRET")
        values = {name: os.getenv(name, "").strip() for name in names}
        if not any(values.values()):
            return None
        if not all(values.values()):
            raise ValueError("Для OIDC задайте issuer, client ID и client secret вместе.")
        issuer = values["DVOINIK_OIDC_ISSUER"].rstrip("/")
        _https(issuer, "DVOINIK_OIDC_ISSUER")
        origin = os.getenv("DVOINIK_PUBLIC_ORIGIN", "")
        if not origin:
            raise ValueError("OIDC требует DVOINIK_PUBLIC_ORIGIN с HTTPS-адресом сервиса.")
        claim = os.getenv("DVOINIK_OIDC_USERNAME_CLAIM", "preferred_username")
        if not _CLAIM.fullmatch(claim):
            raise ValueError("DVOINIK_OIDC_USERNAME_CLAIM содержит недопустимое имя claim.")
        if not 1 <= len(values["DVOINIK_OIDC_CLIENT_ID"]) <= 300:
            raise ValueError("DVOINIK_OIDC_CLIENT_ID должен содержать 1–300 символов.")
        if not 1 <= len(values["DVOINIK_OIDC_CLIENT_SECRET"]) <= 1000:
            raise ValueError("DVOINIK_OIDC_CLIENT_SECRET должен содержать 1–1000 символов.")
        return cls(
            issuer,
            values["DVOINIK_OIDC_CLIENT_ID"],
            values["DVOINIK_OIDC_CLIENT_SECRET"],
            origin + "/api/oidc/callback",
            claim,
        )


def _https(value, label):
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise OIDCError(f"{label}: некорректный URL.") from exc
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise OIDCError(f"{label}: требуется HTTPS URL без учётных данных.")
    return value


def new_transaction():
    """Return browser cookie, state, PKCE verifier/challenge and nonce."""
    transaction = secrets.token_urlsafe(32)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(challenge).rstrip(b"=").decode()
    nonce = secrets.token_urlsafe(32)
    return transaction, state, verifier, challenge, nonce


class OIDCClient:
    def __init__(self, config: OIDCConfig, *, transport=None):
        self.config = config
        self.http = httpx.Client(timeout=10, follow_redirects=False, transport=transport)
        self._metadata = None

    def close(self):
        self.http.close()

    def metadata(self):
        if self._metadata is not None:
            return self._metadata
        try:
            response = self.http.get(self.config.issuer + "/.well-known/openid-configuration")
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OIDCError("Провайдер SSO не вернул корректную OIDC-конфигурацию.") from exc
        if not isinstance(data, dict) or data.get("issuer") != self.config.issuer:
            raise OIDCError("Issuer в OIDC-конфигурации не совпадает с настройкой.")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not isinstance(data.get(key), str):
                raise OIDCError(f"OIDC-конфигурация не содержит {key}.")
            _https(data[key], key)
        if "code" not in data.get("response_types_supported", ["code"]):
            raise OIDCError("OIDC-провайдер не поддерживает authorization code.")
        if "S256" not in data.get("code_challenge_methods_supported", ["S256"]):
            raise OIDCError("OIDC-провайдер не поддерживает PKCE S256.")
        self._metadata = data
        return data

    def authorization_url(self, state, challenge, nonce):
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.config.client_id,
                "redirect_uri": self.config.redirect_uri,
                "scope": "openid profile",
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        separator = "&" if "?" in self.metadata()["authorization_endpoint"] else "?"
        return self.metadata()["authorization_endpoint"] + separator + query

    def complete(self, code, verifier, nonce_hash):
        if not isinstance(code, str) or not 1 <= len(code) <= 2048:
            raise OIDCError("OIDC-провайдер вернул недопустимый код.")
        try:
            response = self.http.post(
                self.metadata()["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.config.redirect_uri,
                    "code_verifier": verifier,
                },
                auth=(self.config.client_id, self.config.client_secret),
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            tokens = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OIDCError("Не удалось проверить код входа у OIDC-провайдера.") from exc
        if not isinstance(tokens, dict) or not isinstance(tokens.get("id_token"), str):
            raise OIDCError("OIDC-провайдер не вернул ID token.")
        username = self._verified_username(tokens["id_token"], nonce_hash)
        return username

    def _verified_username(self, encoded, nonce_hash):
        metadata = self.metadata()
        try:
            header = jwt.get_unverified_header(encoded)
            algorithm = header.get("alg")
            if algorithm not in _ALLOWED_ALGORITHMS:
                raise OIDCError("OIDC ID token использует неподдерживаемый алгоритм.")
            jwks = self.http.get(metadata["jwks_uri"], headers={"Accept": "application/json"})
            jwks.raise_for_status()
            keys = jwks.json().get("keys", [])
            key_id = header.get("kid")
            candidates = [
                key for key in keys if isinstance(key, dict) and (not key_id or key.get("kid") == key_id)
            ]
            if len(candidates) != 1:
                raise OIDCError("Не удалось однозначно выбрать ключ подписи OIDC ID token.")
            claims = jwt.decode(
                encoded,
                jwt.PyJWK(candidates[0]).key,
                algorithms=[algorithm],
                audience=self.config.client_id,
                issuer=self.config.issuer,
                leeway=30,
                options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]},
            )
        except (httpx.HTTPError, ValueError, KeyError, AttributeError, jwt.PyJWTError) as exc:
            if isinstance(exc, OIDCError):
                raise
            raise OIDCError("OIDC ID token не прошёл проверку подписи, срока, issuer или audience.") from exc
        nonce = claims.get("nonce")
        if not isinstance(nonce, str) or not hmac.compare_digest(digest(nonce), nonce_hash):
            raise OIDCError("OIDC ID token не совпадает с исходным запросом входа.")
        username = claims.get(self.config.username_claim)
        if not isinstance(username, str):
            raise OIDCError(f"OIDC ID token не содержит {self.config.username_claim}.")
        return username
