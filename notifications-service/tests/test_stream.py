"""Durable notification stream contract tests; no broker or DEV database required."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from fastapi.testclient import TestClient

from notifications_app import main


def test_stream_is_disabled_by_default(monkeypatch):
    monkeypatch.setenv("NOTIFICATIONS_STREAM_ENABLED", "false")
    with TestClient(main.app) as client:
        assert client.get("/notifications/stream").status_code == 503


def test_stream_rejects_service_token(monkeypatch):
    secret = "test-only-notifications-secret-at-least-32-bytes"
    monkeypatch.setenv("JWT_SECRET", secret)
    monkeypatch.setenv("JWT_SECRET_FILE", "")
    monkeypatch.setenv("NOTIFICATIONS_STREAM_ENABLED", "true")
    token = jwt.encode(
        {"sub": str(uuid4()), "kind": "service", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        secret,
        algorithm="HS256",
    )
    with TestClient(main.app) as client:
        assert client.get("/notifications/stream", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_replay_stops_on_expiration_or_database_failure(monkeypatch):
    from notifications_app.repository import Notification

    monkeypatch.setenv("NOTIFICATIONS_STREAM_ENABLED", "true")
    owner = uuid4()
    item = Notification(id=uuid4(), recipient=owner, channel="in-app", subject="test",
                        body="private", read=False, created_at=datetime.now(timezone.utc))

    class Repository:
        def stream_after(self, recipient, cursor):
            assert recipient == owner
            if cursor:
                raise main.psycopg.OperationalError("unavailable")
            return [item, item.model_copy(update={"id": uuid4()})]

    monkeypatch.setattr(main, "_repository", Repository)
    with TestClient(main.app) as client:
        identities = iter([owner, owner, main._error(401, "expired", "expired")])
        monkeypatch.setattr(main, "_recipient", lambda _: next(identities))
        response = client.get("/notifications/stream")
        assert response.text.count("event: notification") == 1
        monkeypatch.setattr(main, "_recipient", lambda _: owner)
        assert client.get("/notifications/stream").text.count("event: notification") == 2
