"""Notification HTTP and real PostgreSQL integration tests.

Set TEST_NOTIFICATIONS_DATABASE_URL to a disposable PostgreSQL database.
"""

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "notifications-service"))
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import httpx
import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.permissions import (
    AuthenticationRequired, PermissionDenied, authentication_required_response,
    permission_denied_response,
)
from app.api.router import api_router
from app.core.config import settings
from app.middleware.correlation_id import CorrelationIdMiddleware
from app.middleware.jwt_auth import JWTAuthenticationMiddleware
from app.api.dependencies import get_upstream_service
from app.services.upstreams import UpstreamService
from notifications_app.main import app as notifications_app
from notifications_app.migrate import migrate
from notifications_app.repository import NotificationInput, NotificationRepository

SECRET = "test-only-notifications-secret-at-least-32-bytes"
DB_URL = os.getenv("TEST_NOTIFICATIONS_DATABASE_URL", "")


def token(subject, kind="user", **extra):
    return jwt.encode({"sub": str(subject), "kind": kind, "role": "user",
                       "exp": datetime.now(timezone.utc) + timedelta(minutes=5), **extra}, SECRET, algorithm="HS256")


def headers(subject, kind="user", **extra):
    return {"Authorization": f"Bearer {token(subject, kind, **extra)}"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", SECRET)
    monkeypatch.setattr(settings, "jwt_issuer", "")
    monkeypatch.setattr(settings, "jwt_audience", "")
    monkeypatch.setattr(settings, "public_test_routes", True)
    monkeypatch.setattr(settings, "notifications_url", "http://notifications")
    monkeypatch.setenv("NOTIFICATIONS_DATABASE_URL", DB_URL)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("JWT_SECRET_FILE", "")
    monkeypatch.setenv("JWT_ISSUER", "")
    monkeypatch.setenv("JWT_AUDIENCE", "")
    app = FastAPI()
    app.add_middleware(JWTAuthenticationMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.add_exception_handler(AuthenticationRequired, authentication_required_response)
    app.add_exception_handler(PermissionDenied, permission_denied_response)
    app.include_router(api_router)
    upstream = UpstreamService(client=httpx.AsyncClient(transport=httpx.ASGITransport(app=notifications_app)),
                               timeout=httpx.Timeout(5), config=settings)
    app.dependency_overrides[get_upstream_service] = lambda: upstream
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def repository():
    if not DB_URL:
        pytest.skip("TEST_NOTIFICATIONS_DATABASE_URL is not configured")
    database_name = psycopg.conninfo.conninfo_to_dict(DB_URL).get("dbname", "")
    if not (database_name.startswith("test_") or database_name.endswith("_test")):
        pytest.fail("Refusing to truncate a database without a test-specific name")
    migrate(DB_URL)
    with psycopg.connect(DB_URL) as connection:
        connection.execute("TRUNCATE notification_deliveries, notifications")
    return NotificationRepository(DB_URL)


def item(recipient, event_id):
    return NotificationInput(event_id=event_id, recipient=recipient, channel="in-app", subject="Subject", body="Body")


def test_auth_errors_and_openapi(client):
    user = uuid4()
    for auth in ({}, {"Authorization": "Bearer invalid"}):
        response = client.get("/api/notifications", headers=auth)
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid authentication credentials"}
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.headers.get("x-correlation-id")
    for claims in (headers(user, "service"), headers("invalid", "user"), headers(user, "unknown", role="user")):
        response = client.get("/api/notifications", headers=claims)
        assert response.status_code == 403
        assert response.json()["code"] in {"USER_IDENTITY_REQUIRED", "INSUFFICIENT_PERMISSIONS"}
    schema = client.get("/openapi.json").json()
    route = schema["paths"]["/api/notifications"]["get"]
    assert route["security"] and {"200", "401", "403", "503"} <= route["responses"].keys()


def test_queries_idempotency_and_restart(client, repository):
    alice, bob, nobody = uuid4(), uuid4(), uuid4()
    first = item(alice, "event-1")
    assert repository.store(first)
    assert not repository.store(first)
    assert repository.store(item(bob, "event-1"))
    assert repository.store(item(alice, "event-2"))
    with psycopg.connect(DB_URL) as connection:
        connection.execute("UPDATE notifications SET read = true WHERE recipient = %s AND event_id = %s", (alice, "event-1"))
    response = client.get("/api/notifications", headers=headers(alice, user_id=str(bob)))
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok" and len(data["data"]["notifications"]) == 2
    assert all(row["recipient"] == str(alice) for row in data["data"]["notifications"])
    assert data["data"]["notifications"][0]["read"] is False
    filtered = client.get("/api/notifications?unreadOnly=true", headers=headers(alice)).json()
    assert len(filtered["data"]["notifications"]) == 1
    assert client.get("/api/notifications", headers=headers(nobody)).json() == {"status": "ok", "data": {"notifications": []}}
    assert len(client.get("/api/notifications?userId=" + str(alice), headers=headers(bob)).json()["data"]["notifications"]) == 1
    # A fresh interpreter and connection must observe the committed rows.
    result = subprocess.run([sys.executable, "-c", "import sys; from uuid import UUID; from notifications_app.repository import NotificationRepository; print(len(NotificationRepository(sys.argv[1]).list_for_recipient(UUID(sys.argv[2]))))", DB_URL, str(alice)], capture_output=True, text=True, check=True, env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "notifications-service")})
    assert result.stdout.strip() == "2"
    migrate(DB_URL)
    assert len(NotificationRepository(DB_URL).list_for_recipient(alice)) == 2


def test_unavailable_database(client, monkeypatch):
    monkeypatch.setenv("NOTIFICATIONS_DATABASE_URL", "")
    response = client.get("/api/notifications", headers=headers(uuid4()))
    assert response.status_code == 503
    assert response.json() == {"status": "error", "code": "NOTIFICATIONS_UNAVAILABLE", "message": "Notifications are temporarily unavailable"}


def test_gateway_notification_mutations_are_recipient_scoped(client, repository):
    """Exercise Gateway -> service -> disposable PostgreSQL with two users."""
    alice, bob = uuid4(), uuid4()
    for recipient, event_id in ((alice, "alice-first"), (alice, "alice-second"),
                                (alice, "alice-third"), (bob, "bob-only")):
        assert repository.store(item(recipient, event_id))

    alice_headers, bob_headers = headers(alice), headers(bob)
    alice_page_1 = client.get("/api/notifications?limit=2&offset=0", headers=alice_headers)
    alice_page_2 = client.get("/api/notifications?limit=2&offset=2", headers=alice_headers)
    assert alice_page_1.status_code == alice_page_2.status_code == 200
    first_page = alice_page_1.json()["data"]["notifications"]
    second_page = alice_page_2.json()["data"]["notifications"]
    assert len(first_page) == 2 and len(second_page) == 1
    assert len({row["id"] for row in first_page + second_page}) == 3
    assert all(row["recipient"] == str(alice) for row in first_page + second_page)
    assert client.get("/api/notifications?limit=101", headers=alice_headers).status_code == 422
    assert client.get("/api/notifications?offset=-1", headers=alice_headers).status_code == 422
    assert client.get("/api/notifications/unread-count", headers=alice_headers).json()["data"]["count"] == 3
    assert client.get("/api/notifications/unread-count", headers=bob_headers).json()["data"]["count"] == 1

    alice_id = first_page[0]["id"]
    bob_row = client.get("/api/notifications", headers=bob_headers).json()["data"]["notifications"][0]
    assert client.post(f"/api/notifications/{alice_id}/read", headers=bob_headers).status_code == 404
    assert client.post(f"/api/notifications/{bob_row['id']}/read", headers=alice_headers).status_code == 404
    assert client.get("/api/notifications/unread-count", headers=alice_headers).json()["data"]["count"] == 3
    assert client.post(f"/api/notifications/{alice_id}/read", headers=alice_headers).status_code == 200
    assert client.get("/api/notifications?unreadOnly=true", headers=alice_headers).json()["data"]["notifications"] == [
        row for row in first_page + second_page if row["id"] != alice_id
    ]
    assert client.post("/api/notifications/read-all", headers=bob_headers).json()["data"]["updated"] == 1
    assert client.get("/api/notifications/unread-count", headers=alice_headers).json()["data"]["count"] == 2
    assert client.post("/api/notifications/read-all", headers=alice_headers).json()["data"]["updated"] == 2
    assert client.get("/api/notifications/unread-count", headers=alice_headers).json()["data"]["count"] == 0
    assert client.get("/api/notifications/unread-count", headers=bob_headers).json()["data"]["count"] == 0


def test_stream_auth_and_contract(client):
    path = "/api/notifications/stream"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=headers(uuid4(), exp=1)).status_code == 401
    assert client.get(path, headers=headers(uuid4(), kind="service")).status_code == 403
    assert client.get(path, headers=headers("bad-sub")).status_code == 403
    operation = client.get("/openapi.json").json()["paths"][path]["get"]
    assert operation["parameters"][0]["name"] == "Last-Event-ID"
    assert set(operation["responses"]) == {"200", "400", "401", "403", "503"}
    assert "text/event-stream" in operation["responses"]["200"]["content"]


def test_stream_relay_closes_on_read_error(client, monkeypatch):
    closed = []

    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b": heartbeat\n\n"
            raise httpx.ReadTimeout("stalled")

        async def aclose(self):
            closed.append(True)

    async def send(self, request, *, stream):
        assert stream and request.headers["Last-Event-ID"] == cursor
        assert "x-user-id" not in request.headers and not request.url.query
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=BrokenStream())

    cursor = str(uuid4())
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    response = client.get("/api/notifications/stream?userId=other",
                          headers={**headers(uuid4()), "Last-Event-ID": cursor, "X-User-Id": "other"})
    assert response.content == b": heartbeat\n\n"
    assert closed == [True]


def test_stream_unavailable_before_headers(client, monkeypatch):
    async def timeout(self, request, *, stream):
        raise httpx.ReadTimeout("stalled")

    monkeypatch.setattr(httpx.AsyncClient, "send", timeout)
    response = client.get("/api/notifications/stream", headers=headers(uuid4()))
    assert response.status_code == 503
    assert response.json()["code"] == "NOTIFICATIONS_UNAVAILABLE"
