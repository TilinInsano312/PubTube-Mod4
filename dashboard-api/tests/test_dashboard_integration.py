"""Verify the HTTP contract through real aggregation and a simulated M3 source."""

import asyncio
from datetime import datetime, timedelta, timezone

import jwt
from dashboard_app.core.config import settings
from dashboard_app.services.dashboard import PublicationDashboardAdapter

import httpx
import pytest
from fastapi.testclient import TestClient

from dashboard_app.main import app, create_app
from dashboard_app.services.publication_dashboard import (
    PublicationDashboardService,
    PublicationRecord,
)


BASE_TIME = datetime(2026, 10, 1, tzinfo=timezone.utc)


def publication(identifier: str, state: str, day: int = 0) -> PublicationRecord:
    return PublicationRecord(
        id=identifier,
        content_id=f"content-{identifier}",
        state=state,
        schedule_at=BASE_TIME + timedelta(days=day),
        timezone="UTC",
    )


class SimulatedM3Source:
    """Return records without filtering, or reproduce a source failure."""

    def __init__(self) -> None:
        self.records: list[PublicationRecord] = []
        self.error: Exception | None = None
        self.calls: list[tuple[datetime | None, datetime | None]] = []

    async def list_publications(self, *, from_at=None, to_at=None):
        self.calls.append((from_at, to_at))
        if self.error is not None:
            raise self.error
        return self.records


@pytest.fixture
def dashboard_integration(monkeypatch):
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "jwt_secret", "test-only-secret-at-least-32-characters")
    monkeypatch.setattr(settings, "jwt_secret_file", "")
    test_app = create_app()
    source = SimulatedM3Source()
    class ScopedProjection:
        def query(self, owner, *, from_at, to_at, **kwargs):
            assert owner == "viewer" and kwargs["require_ready"]
            adapter = PublicationDashboardAdapter(PublicationDashboardService(source))
            return asyncio.run(adapter.aggregate(from_=from_at, to=to_at)).model_dump(), []
    test_app.state.publication_projection = ScopedProjection()
    with TestClient(test_app) as client:
        token = jwt.encode({"sub":"viewer", "kind":"user", "exp":datetime.now(timezone.utc) + timedelta(minutes=5)}, settings.jwt_secret, algorithm="HS256")
        client.headers["Authorization"] = "Bearer " + token
        yield client, source


@pytest.mark.parametrize("state", ["scheduled", "published", "failed"])
def test_endpoint_aggregates_each_state(dashboard_integration, state):
    client, source = dashboard_integration
    source.records = [publication("first", state), publication("second", state)]
    response = client.get("/api/dashboard", headers={"X-Correlation-Id": "dashboard-state"})
    expected = {"scheduled": 0, "published": 0, "failed": 0}
    expected[state] = 2
    assert response.status_code == 200
    assert {k: response.json()["data"][k] for k in expected} == expected
    assert response.headers["X-Correlation-Id"] == "dashboard-state"
    assert source.calls == [(None, None)]


def test_endpoint_aggregates_combined_states(dashboard_integration):
    client, source = dashboard_integration
    source.records = [
        publication("s1", "scheduled"), publication("s2", "scheduled"),
        publication("p1", "published"), publication("f1", "failed"),
    ]
    response = client.get("/api/dashboard")
    assert response.status_code == 200
    assert {k: response.json()["data"][k] for k in ("scheduled", "published", "failed")} == {"scheduled": 2, "published": 1, "failed": 1}


@pytest.mark.parametrize("params, expected, lower, upper", [
    (
        {"from": "2026-10-01"}, {"scheduled": 1, "published": 1, "failed": 1},
        BASE_TIME, None,
    ),
    (
        {"to": "2026-10-02"}, {"scheduled": 1, "published": 1, "failed": 1},
        None, datetime(2026, 10, 2, 23, 59, 59, 999999, tzinfo=timezone.utc),
    ),
    (
        {"from": "2026-10-01", "to": "2026-10-02"},
        {"scheduled": 1, "published": 1, "failed": 0},
        BASE_TIME, datetime(2026, 10, 2, 23, 59, 59, 999999, tzinfo=timezone.utc),
    ),
    (
        {"from": "2026-09-30T21:00:00-03:00", "to": "2026-10-01T00:00:00Z"},
        {"scheduled": 1, "published": 0, "failed": 0}, BASE_TIME, BASE_TIME,
    ),
])
def test_endpoint_filters_actual_records(dashboard_integration, params, expected, lower, upper):
    client, source = dashboard_integration
    source.records = [
        publication("before", "failed", -1), publication("start", "scheduled"),
        publication("end", "published", 1), publication("after", "failed", 2),
    ]
    response = client.get("/api/dashboard", params=params)
    assert response.status_code == 200
    assert {k: response.json()["data"][k] for k in expected} == expected
    assert source.calls == [(lower, upper)]


@pytest.mark.parametrize("records, params", [
    ([], {}),
    ([publication("outside", "scheduled")], {"from": "2026-11-01"}),
])
def test_endpoint_returns_empty_aggregation(dashboard_integration, records, params):
    client, source = dashboard_integration
    source.records = records
    response = client.get("/api/dashboard", params=params)
    assert response.status_code == 200
    assert {k: response.json()["data"][k] for k in ("scheduled", "published", "failed")} == {"scheduled": 0, "published": 0, "failed": 0}


@pytest.mark.parametrize("params", [
    {"from": "2026-02-30"}, {"to": "not-a-date"},
    {"from": "2026-10-03", "to": "2026-10-01"},
])
def test_invalid_date_never_reaches_m3_source(dashboard_integration, params):
    client, source = dashboard_integration
    response = client.get("/api/dashboard", params=params)
    assert response.status_code == 422
    assert response.json()["status"] == "error"
    assert response.json()["code"] == "INVALID_DATE_RANGE"
    assert source.calls == []


@pytest.mark.parametrize("error, status_code, code", [
    (httpx.ConnectError("private M3 connection detail"), 500, "DASHBOARD_ERROR"),
    (httpx.ReadTimeout("private M3 timeout detail"), 504, "DASHBOARD_TIMEOUT"),
    (
        httpx.HTTPStatusError(
            "private M3 server detail",
            request=httpx.Request("GET", "http://module3.test"),
            response=httpx.Response(503),
        ), 500, "DASHBOARD_ERROR",
    ),
])
def test_m3_failure_crosses_aggregation_and_preserves_standard_error(
    dashboard_integration, error, status_code, code,
):
    client, source = dashboard_integration
    source.error = error
    response = client.get("/api/dashboard", headers={"X-Correlation-Id": "m3-failure"})
    assert response.status_code == status_code
    assert set(response.json()) == {"status", "code", "message"}
    assert response.json()["status"] == "error"
    assert response.json()["code"] == code
    assert "private" not in response.text
    assert "data" not in response.json()
    assert response.headers["X-Correlation-Id"] == "m3-failure"
    assert source.calls == [(None, None)]


def test_dashboard_rejects_missing_jwt(dashboard_integration):
    client, source = dashboard_integration
    response = client.get("/api/dashboard", headers={"Authorization": ""})
    assert response.status_code == 401
    assert source.calls == []


def test_unscoped_aggregator_does_not_run(dashboard_integration, monkeypatch):
    _, source = dashboard_integration
    source.records = [publication("real-route", "published")]
    monkeypatch.setattr(app.state, "dashboard_aggregator", PublicationDashboardService(source), raising=False)
    with TestClient(app) as dashboard:
        response = dashboard.get("/api/dashboard")
    assert response.status_code == 503
    assert source.calls == []
