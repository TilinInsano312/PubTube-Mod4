"""Authenticated history contract with M3, including incomplete pages."""
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from dashboard_app.core.config import settings
from dashboard_app.main import create_app


@pytest.mark.parametrize("case, expected", [
    ("complete", 200), ("foreign", 503), ("missing_cursor", 503),
    ("invalid", 503), ("denied", 401), ("timeout", 504),
])
def test_history(monkeypatch, case, expected):
    secret = "test-only-history-key-at-least-32-characters"
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "m3_url", "http://module3.test")
    monkeypatch.setattr(settings, "jwt_secret", secret)
    monkeypatch.setattr(settings, "jwt_secret_file", "")
    monkeypatch.setattr(settings, "jwt_issuer", "")
    monkeypatch.setattr(settings, "jwt_audience", "")
    claims = {"kind": "user", "sub": "alice", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
    headers = {"Authorization": "Bearer " + jwt.encode(claims, secret, algorithm="HS256"),
               "X-Correlation-Id": "history-test"}
    calls = []

    async def get(self, url, *, headers, params):
        request = httpx.Request("GET", url, headers=headers, params=params)
        calls.append(request)
        if case == "timeout":
            raise httpx.ReadTimeout("timeout")
        if case == "denied":
            return httpx.Response(401, request=request)
        if case == "invalid":
            return httpx.Response(200, request=request, json={})
        first = "cursor" not in params
        item = dict(publishId="one", ownerId="bob" if case == "foreign" else "alice",
                    state="pending", scheduleAt="2026-01-01T10:00:00Z", version=1)
        items = [item] if first else [
            dict(item, version=2, state="published"),
            dict(item, publishId="two"), dict(item, publishId="three", scheduleAt="2027-01-01T00:00:00Z"),
        ]
        return httpx.Response(200, request=request, json={
            "items": items, "hasMore": first,
            "nextCursor": "next" if first and case != "missing_cursor" else None,
        })

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    with TestClient(create_app()) as client:
        assert client.get("/api/dashboard").status_code == 401
        assert not calls
        result = client.get("/api/dashboard?to=2026-01-01", headers=headers)
    assert result.status_code == expected
    assert calls[0].url.path == "/api/publish"
    assert calls[0].url.params["ownerId"] == "alice"
    assert "to" not in calls[0].url.params
    for name, value in headers.items():
        assert calls[0].headers[name] == value
    if expected == 200:
        assert calls[1].url.params["cursor"] == "next"
        assert result.json()["data"] == {"scheduled": 1, "published": 1, "failed": 0}
