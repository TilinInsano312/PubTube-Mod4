"""Gateway authentication contract and cookie isolation tests.

The upstream is deliberately simulated: these tests do not establish that the
real Module 3, its database, or browser cookie policies work end to end.
"""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.clients.http import UpstreamHttpClient
from app.core.config import settings
from app.middleware.jwt_auth import JWTAuthenticationMiddleware
from app.middleware.rate_limit import RateLimitMiddleware

SECRET = "test-only-auth-secret-with-at-least-32-bytes"


@pytest.fixture
def auth_client(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", SECRET)
    monkeypatch.setattr(settings, "jwt_issuer", "")
    monkeypatch.setattr(settings, "jwt_audience", "")
    monkeypatch.setattr(settings, "public_test_routes", False)
    app = FastAPI()
    app.add_middleware(JWTAuthenticationMiddleware)

    @app.api_route("/api/auth/{action}", methods=["GET", "POST"])
    def auth(action: str, request: Request):
        return {"action": action, "kind": getattr(request.state, "kind", None)}

    @app.get("/api/content/example")
    def protected():
        return {"ok": True}

    with TestClient(app) as client:
        yield client


def token(**claims):
    payload = {"sub": "user-1", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
    payload.update(claims)
    return jwt.encode(payload, SECRET, algorithm="HS256")


@pytest.mark.parametrize("action", ["register", "login", "refresh", "logout", "token"])
def test_public_auth_routes_are_post_only(auth_client, action):
    assert auth_client.post(f"/api/auth/{action}").status_code == 200
    assert auth_client.get(f"/api/auth/{action}").status_code == 401
    assert auth_client.post(f"/api/auth/{action}/extra").status_code == 401


@pytest.mark.parametrize("claims", [
    {"sub": ""}, {"sub": "   "}, {"sub": None},
    {"exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
])
def test_invalid_identity_or_expiration_is_rejected(auth_client, claims):
    assert auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token(**claims)}"}).status_code == 401


def test_missing_subject_and_wrong_signature_are_rejected(auth_client):
    exp = datetime.now(timezone.utc) + timedelta(minutes=5)
    missing = jwt.encode({"exp": exp}, SECRET, algorithm="HS256")
    wrong = jwt.encode({"sub": "user", "exp": exp}, "wrong-key-that-is-long-enough-for-hs256", algorithm="HS256")
    for value in (missing, wrong, "not-a-jwt"):
        assert auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {value}"}).status_code == 401


@pytest.mark.parametrize(("claims", "expected"), [
    ({"kind": "user", "role": "admin"}, "user"),
    ({"kind": "service", "role": "admin"}, "service"),
    ({"role": "user"}, "user"),
    ({"role": "admin"}, "service"),
])
def test_user_and_legacy_service_kinds(auth_client, claims, expected):
    response = auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token(**claims)}"})
    assert response.status_code == 200
    assert response.json()["kind"] == expected


def test_auth_rate_limit_is_separate(monkeypatch):
    monkeypatch.setattr(settings, "auth_rate_limit_requests", 2)
    monkeypatch.setattr(settings, "auth_rate_limit_window_seconds", 60)
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware, max_requests=20)

    @app.post("/api/auth/{action}")
    def auth(action: str):
        return {"action": action}

    with TestClient(app) as client:
        assert client.post("/api/auth/login").status_code == 200
        assert client.post("/api/auth/register").status_code == 200
        assert client.post("/api/auth/login").status_code == 429
        assert client.post("/api/auth/refresh").status_code == 200


def test_concurrent_requests_never_reuse_upstream_cookies():
    async def exercise():
        seen = []

        async def handler(request):
            await asyncio.sleep(0)
            seen.append((request.url.path, request.headers.get("cookie")))
            return httpx.Response(200, headers={"Set-Cookie": "pubtube_refresh=upstream-secret; Path=/api/auth"})

        shared = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        upstream = UpstreamHttpClient(module="module3", base_url="http://m3", client=shared, timeout=httpx.Timeout(5))
        try:
            await asyncio.gather(
                upstream.request("POST", "/api/auth/refresh", headers={"Cookie": "pubtube_refresh=alice"}),
                upstream.request("POST", "/api/auth/refresh", headers={"Cookie": "pubtube_refresh=bob"}),
                upstream.request("POST", "/api/auth/login"),
            )
            await upstream.request("POST", "/api/auth/refresh")
            assert sorted(cookie for _, cookie in seen if cookie) == ["pubtube_refresh=alice", "pubtube_refresh=bob"]
            assert len(seen) == 4
            assert not shared.cookies
        finally:
            await shared.aclose()

    asyncio.run(exercise())
