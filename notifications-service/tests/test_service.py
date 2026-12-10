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
