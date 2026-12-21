"""Exercise Gateway forwarding through the real dashboard API and domain service."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_upstream_service
from app.core.config import settings
from app.main import app as gateway
from app.services.upstreams import UpstreamService
from dashboard_app.main import create_app
from dashboard_app.core.config import settings as dashboard_settings
from dashboard_app.services.dashboard import PublicationDashboardAdapter
from dashboard_app.services.publication_dashboard import PublicationDashboardService, PublicationRecord


@pytest.fixture
def stack(monkeypatch):
    monkeypatch.setattr(settings, "public_test_routes", False)
    monkeypatch.setattr(settings, "dashboard_url", "http://dashboard.test")
    monkeypatch.setattr(settings, "jwt_secret", "integration-dashboard-test-secret-123456")
    monkeypatch.setattr(dashboard_settings, "jwt_secret", settings.jwt_secret)
    monkeypatch.setattr(dashboard_settings, "jwt_secret_file", "")
    calls = []

    class Source:
        async def list_publications(self, **filters):
            calls.append(filters)
            return [PublicationRecord("one", "content-one", "published", datetime(2026, 10, 1, tzinfo=timezone.utc), "UTC")]

    dashboard = create_app()
    class ScopedProjection:
        def query(self, owner, *, from_at, to_at, **kwargs):
            assert owner == "viewer" and kwargs["require_ready"]
            adapter = PublicationDashboardAdapter(PublicationDashboardService(Source()))
            return asyncio.run(adapter.aggregate(from_=from_at, to=to_at)).model_dump(), []
    dashboard.state.publication_projection = ScopedProjection()
    upstream_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=dashboard))
    service = UpstreamService(client=upstream_client, timeout=httpx.Timeout(2), config=settings)
    gateway.dependency_overrides[get_upstream_service] = lambda: service
    try:
        with TestClient(gateway) as client:
            token = jwt.encode({"sub": "viewer", "kind": "user", "role": "viewer", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                               settings.jwt_secret, algorithm="HS256")
            client.headers["Authorization"] = "Bearer " + token
            yield client, calls, dashboard
    finally:
        gateway.dependency_overrides.pop(get_upstream_service, None)
        asyncio.run(upstream_client.aclose())


def test_authenticated_request_reaches_real_aggregation(stack):
    client, calls, dashboard = stack
    response = client.get("/api/dashboard", headers={"X-Correlation-Id": "stack-smoke"})
    assert response.status_code == 200
    assert {k: response.json()["data"][k] for k in ("scheduled", "published", "failed")} == {"scheduled": 0, "published": 1, "failed": 0}
    assert response.headers["X-Correlation-Id"] == "stack-smoke"
    assert calls == [{"from_at": None, "to_at": None}]
    assert dashboard.state.request_count.labels(method="GET", route="/api/dashboard", status="200")._value.get() == 1


@pytest.mark.parametrize("params,expected", [
    ({"from": "2026-10-02"}, 0), ({"from": "2026-10-01", "to": "2026-10-01"}, 1),
])
def test_dates_are_validated_and_filtered_by_dashboard_service(stack, params, expected):
    client, calls, _ = stack
    response = client.get("/api/dashboard", params=params)
    assert response.status_code == 200
    assert response.json()["data"]["published"] == expected
    assert len(calls) == 1


def test_invalid_dates_never_call_publication_source(stack):
    client, calls, _ = stack
    response = client.get("/api/dashboard?from=invalid")
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_DATE_RANGE"
    assert calls == []
