"""Generic OIDC foundation with an isolated mock provider, never a real bank IdP."""

import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from dvoinik.api import create_app
from dvoinik.auth import AuthStore

PASSWORD = "test-only-oidc-password"
ISSUER = "https://idp.example"


@pytest.fixture
def provider():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update({"kid": "test-key", "use": "sig", "alg": "RS256"})
    state = {"nonce": "", "token_requests": 0}

    def handler(request):
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": ISSUER + "/authorize",
                    "token_endpoint": ISSUER + "/token",
                    "jwks_uri": ISSUER + "/jwks",
                    "response_types_supported": ["code"],
                    "code_challenge_methods_supported": ["S256"],
                },
            )
        if request.url.path == "/token":
            state["token_requests"] += 1
            now = int(time.time())
            token = jwt.encode(
                {
                    "sub": "oidc-subject",
                    "iss": ISSUER,
                    "aud": "client-test",
                    "iat": now,
                    "exp": now + 300,
                    "nonce": state["nonce"],
                    "preferred_username": state.get("username", "alice"),
                },
                private,
                algorithm="RS256",
                headers={"kid": "test-key"},
            )
            return httpx.Response(200, json={"id_token": token, "access_token": "not-used"})
        if request.url.path == "/jwks":
            return httpx.Response(200, json={"keys": [jwk]})
        return httpx.Response(404)

    state["handler"] = handler
    state["public"] = public
    return state


@pytest.fixture
def app(tmp_path, monkeypatch, provider):
    path = tmp_path / "oidc.sqlite3"
    AuthStore(path).create_user("alice", "Алиса", PASSWORD)
    monkeypatch.setenv("DVOINIK_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("DVOINIK_OIDC_CLIENT_ID", "client-test")
    monkeypatch.setenv("DVOINIK_OIDC_CLIENT_SECRET", "test-secret-not-a-real-credential")
    monkeypatch.setenv("DVOINIK_PUBLIC_ORIGIN", "https://demo.example.org")
    application = create_app(path, mode="local")
    application.state.runtime.oidc.http.close()
    application.state.runtime.oidc.http = httpx.Client(transport=httpx.MockTransport(provider["handler"]))
    yield application
    application.state.jobs.close()
    application.state.runtime.oidc.close()


def start(client):
    response = client.get("/api/oidc/start", follow_redirects=False)
    assert response.status_code == 307, response.text
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["response_type"] == ["code"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["https://demo.example.org/api/oidc/callback"]
    return query


def test_oidc_existing_account_pkce_nonce_and_single_use_callback(app, provider):
    client = TestClient(app, base_url="https://demo.example.org")
    assert client.get("/api/public/config").json()["oidc_available"] is True
    query = start(client)
    provider["nonce"] = query["nonce"][0]
    callback = client.get(
        "/api/oidc/callback",
        params={"code": "provider-code", "state": query["state"][0]},
        headers={"Sec-Fetch-Site": "cross-site"},
        follow_redirects=False,
    )
    assert callback.status_code == 307, callback.text
    assert callback.headers["location"] == "/#/archive"
    assert provider["token_requests"] == 1
    session = client.get("/api/session")
    assert session.status_code == 200, session.text
    assert session.json()["user"]["username"] == "alice"
    assert session.json()["user"]["role"] == "analyst"

    replay = client.get(
        "/api/oidc/callback",
        params={"code": "provider-code", "state": query["state"][0]},
        follow_redirects=False,
    )
    assert replay.status_code == 401
    assert provider["token_requests"] == 1


def test_oidc_requires_initiating_browser_and_preprovisioned_active_account(app, provider):
    initiator = TestClient(app, base_url="https://demo.example.org")
    query = start(initiator)
    provider["nonce"] = query["nonce"][0]
    other_browser = TestClient(app, base_url="https://demo.example.org")
    missing_cookie = other_browser.get(
        "/api/oidc/callback",
        params={"code": "provider-code", "state": query["state"][0]},
        follow_redirects=False,
    )
    assert missing_cookie.status_code == 401

    provider["username"] = "unknown"
    query = start(initiator)
    provider["nonce"] = query["nonce"][0]
    unknown = initiator.get(
        "/api/oidc/callback",
        params={"code": "provider-code", "state": query["state"][0]},
        follow_redirects=False,
    )
    assert unknown.status_code == 401
    assert initiator.get("/api/session").status_code == 401


def test_oidc_configuration_is_disabled_or_fails_closed(tmp_path, monkeypatch):
    monkeypatch.delenv("DVOINIK_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("DVOINIK_OIDC_CLIENT_ID", raising=False)
    monkeypatch.delenv("DVOINIK_OIDC_CLIENT_SECRET", raising=False)
    application = create_app(tmp_path / "disabled.sqlite3", mode="local")
    client = TestClient(application, base_url="http://127.0.0.1")
    assert client.get("/api/public/config").json()["oidc_available"] is False
    assert client.get("/api/oidc/start", follow_redirects=False).status_code == 404
    application.state.jobs.close()

    monkeypatch.setenv("DVOINIK_OIDC_ISSUER", ISSUER)
    with pytest.raises(ValueError, match="вместе"):
        create_app(tmp_path / "partial.sqlite3", mode="local")
