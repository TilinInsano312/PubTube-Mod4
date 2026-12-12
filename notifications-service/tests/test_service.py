"""Private service must never trust a forged caller identity."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from fastapi.testclient import TestClient

from notifications_app.main import app


def test_direct_requests_require_verified_user_token(monkeypatch):
    secret = "test-only-notifications-secret-at-least-32-bytes"
    monkeypatch.setenv("JWT_SECRET", secret)
    monkeypatch.setenv("JWT_SECRET_FILE", "")
    token = jwt.encode({"sub": str(uuid4()), "kind": "service", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, secret, algorithm="HS256")
    with TestClient(app) as client:
        assert client.get("/notifications", headers={"X-User-Id": str(uuid4())}).status_code == 401
        assert client.get("/notifications", headers={"Authorization": "Bearer " + token}).status_code == 403
        for method, path in (("GET", "/notifications/unread-count"),
                             ("POST", "/notifications/read-all"),
                             ("POST", f"/notifications/{uuid4()}/read")):
            assert client.request(method, path).status_code == 401
            assert client.request(method, path, headers={"Authorization": "Bearer " + token}).status_code == 403


def test_recipient_scoping_and_pagination(monkeypatch):
    from notifications_app import main

    secret = "test-only-notifications-secret-at-least-32-bytes"
    monkeypatch.setenv("JWT_SECRET", secret)
    monkeypatch.setenv("JWT_SECRET_FILE", "")
    alice, bob, notification = uuid4(), uuid4(), uuid4()
    expires = datetime.now(timezone.utc) + timedelta(minutes=5)

    def bearer(user):
        token = jwt.encode({"sub": str(user), "kind": "user", "exp": expires}, secret, algorithm="HS256")
        return {"Authorization": "Bearer " + token}

    class Repository:
        def __init__(self):
            self.rows = {notification: {"recipient": alice, "read": False}}
            self.calls = []

        def list_for_recipient(self, recipient, unread_only, limit, offset):
            self.calls.append((recipient, unread_only, limit, offset))
            return []

        def unread_count(self, recipient):
            return sum(row["recipient"] == recipient and not row["read"] for row in self.rows.values())

        def mark_read(self, recipient, notification_id):
            row = self.rows.get(notification_id)
            if row is None or row["recipient"] != recipient:
                return False
            row["read"] = True
            return True

        def mark_all_read(self, recipient):
            changed = 0
            for row in self.rows.values():
                if row["recipient"] == recipient and not row["read"]:
                    row["read"] = True
                    changed += 1
            return changed

    repo = Repository()
    monkeypatch.setattr(main, "_repository", lambda: repo)
    with TestClient(app) as client:
        response = client.get("/notifications?unreadOnly=true&limit=5&offset=2", headers=bearer(alice))
        assert response.status_code == 200
        assert repo.calls == [(alice, True, 5, 2)]
        assert client.get("/notifications?limit=101", headers=bearer(alice)).status_code == 422
        assert client.get("/notifications/unread-count", headers=bearer(alice)).json()["data"]["count"] == 1
        assert client.get("/notifications/unread-count", headers=bearer(bob)).json()["data"]["count"] == 0
        assert client.post(f"/notifications/{notification}/read", headers=bearer(bob)).status_code == 404
        assert client.post("/notifications/read-all", headers=bearer(bob)).json()["data"]["updated"] == 0
        assert client.post(f"/notifications/{notification}/read", headers=bearer(alice)).status_code == 200
        assert client.get("/notifications/unread-count", headers=bearer(alice)).json()["data"]["count"] == 0
