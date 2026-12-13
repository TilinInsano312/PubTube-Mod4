"""Tests use an explicitly disposable PostgreSQL database and contractual fixtures."""
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from dashboard_app.core.config import settings
from dashboard_app.main import create_app
from dashboard_app.projection import PublicationEvent, PublicationProjection


@pytest.fixture
def configured_app(monkeypatch):
    url = os.getenv("DASHBOARD_TEST_DATABASE_URL")
    if not url:
        pytest.skip("disposable dashboard database not configured")
    monkeypatch.setattr(settings, "database_url", url)
    monkeypatch.setattr(settings, "jwt_secret", "test-only-secret-at-least-32-characters")
    monkeypatch.setattr(settings, "jwt_secret_file", "")
    monkeypatch.setattr(settings, "jwt_issuer", "")
    monkeypatch.setattr(settings, "jwt_audience", "")
    app = create_app()
    with TestClient(app) as client:
        yield client, app.state.publication_projection


def authorization(owner, kind="user"):
    token = jwt.encode({"sub": owner, "kind": kind, "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                       settings.jwt_secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def test_scoped_api_and_synchronization(configured_app):
    client, repo = configured_app
    alice, bob = str(uuid4()), str(uuid4())
    assert client.get("/ready").status_code == 200
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/dashboard", headers=authorization(alice, "service")).status_code == 403
    response = client.get("/api/dashboard", headers=authorization(alice))
    assert response.status_code == 503 and response.json()["syncStatus"] == "unsynchronized"
    now = datetime.now(timezone.utc)
    repo.apply(PublicationEvent(event_id=str(uuid4()), publication_id=str(uuid4()), content_id="test-content",
                                owner_id=alice, state="scheduled", scheduled_at=now, updated_at=now, version=1))
    repo.set_synchronization_state(alice, "ready")
    repo.set_synchronization_state(bob, "ready")
    assert PublicationProjection(repo.database_url).synchronization_state(alice) == "ready"
    a = client.get("/api/dashboard?state=scheduled&limit=1", headers=authorization(alice))
    b = client.get("/api/dashboard", headers=authorization(bob))
    assert a.status_code == b.status_code == 200
    assert a.json()["data"]["scheduled"] == 1 and len(a.json()["data"]["items"]) == 1
    assert b.json()["data"]["scheduled"] == 0 and b.json()["data"]["items"] == []
    repo.set_synchronization_state(alice, "pending")
    assert client.get("/api/dashboard", headers=authorization(alice)).json()["syncStatus"] == "pending"
    assert client.get("/api/dashboard?from=invalid", headers=authorization(alice)).status_code == 422


def test_legacy_injected_aggregator_never_exposes_unscoped_data(monkeypatch):
    from unittest.mock import AsyncMock
    from dashboard_app.api.routes.dashboard import get_dashboard_aggregator

    monkeypatch.setattr(settings, "database_url", "")
    app = create_app()
    legacy = AsyncMock()
    legacy.aggregate.return_value = {"scheduled": 99, "published": 99, "failed": 99}
    app.state.dashboard_aggregator = legacy
    app.dependency_overrides[get_dashboard_aggregator] = lambda: legacy
    with TestClient(app) as client:
        assert client.get("/api/dashboard").status_code == 503
    legacy.aggregate.assert_not_called()
