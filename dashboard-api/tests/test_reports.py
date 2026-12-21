"""PDF and report scheduling contract tests without an external publication source."""

from datetime import datetime, time, timezone
from uuid import uuid4

import jwt
from fastapi.testclient import TestClient
from pypdf import PdfReader
from io import BytesIO

from dashboard_app.main import create_app
from dashboard_app.core.config import settings
from dashboard_app.reports_pdf import render_report
from dashboard_app.reports_store import ScheduleInput, ReportStore, next_occurrence
from dashboard_app.projection import ProjectionNotReady


def test_pdf_contains_real_counts_and_spanish_text():
    pdf = render_report(
        report_id=uuid4(),
        from_at=None,
        to_at=None,
        counts={"scheduled": 1, "published": 2, "failed": 1},
        rows=[
            {
                "publication_id": "p1",
                "content_id": "niño",
                "state": "published",
                "scheduled_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                "published_at": None,
            }
        ],
        generated_at=datetime.now(timezone.utc),
    )
    assert pdf.startswith(b"%PDF-")
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
    assert "PubTube" in text and "niño" in text and "66.7%" in text


def test_pdf_empty_and_summary_only():
    for rows in ([], None):
        pdf = render_report(
            report_id=uuid4(),
            from_at=None,
            to_at=None,
            counts={"scheduled": 0, "published": 0, "failed": 0},
            rows=rows,
            generated_at=datetime.now(timezone.utc),
        )
        text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
        assert "Sin publicaciones finalizadas" in text
        assert ("Resumido" in text) == (rows is None)


def test_pdf_size_limit():
    try:
        render_report(
            report_id=uuid4(),
            from_at=None,
            to_at=None,
            counts={"scheduled": 0, "published": 0, "failed": 0},
            rows=[],
            generated_at=datetime.now(timezone.utc),
            max_bytes=100,
        )
    except ValueError as exc:
        assert str(exc) == "PDF_SIZE_LIMIT"
    else:
        raise AssertionError("size limit ignored")


def test_schedule_calendar_and_period():
    daily = ScheduleInput(
        name="Semanal",
        frequency="weekly",
        local_time=time(9),
        timezone="America/Santiago",
        day_of_week=0,
    )
    next_run = next_occurrence(daily, datetime(2026, 12, 19, 12, tzinfo=timezone.utc))
    assert (
        next_run.astimezone(
            __import__("zoneinfo").ZoneInfo("America/Santiago")
        ).weekday()
        == 0
    )
    monthly = ScheduleInput(
        name="Mensual",
        frequency="monthly",
        local_time=time(9),
        timezone="America/Santiago",
        day_of_month=31,
    )
    run = next_occurrence(monthly, datetime(2026, 2, 1, tzinfo=timezone.utc))
    assert run.astimezone(__import__("zoneinfo").ZoneInfo("America/Santiago")).day == 28
    start, end = ReportStore.period_for(
        "previous_day", datetime(2026, 12, 19, tzinfo=timezone.utc), "America/Santiago"
    )
    assert start < end


def test_pdf_route_auth_and_unready(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", "test-secret-long-enough-for-hs256-1234")
    monkeypatch.setattr(settings, "m3_url", "")
    app = create_app()

    class Unready:
        def report_snapshot(self, *args, **kwargs):
            raise ProjectionNotReady("unsynchronized")

    app.state.publication_projection = Unready()
    with TestClient(app) as client:
        assert client.get("/api/reports/pdf").status_code == 401
        service = jwt.encode(
            {"sub": "svc", "kind": "service", "exp": 9999999999},
            "test-secret-long-enough-for-hs256-1234",
            algorithm="HS256",
        )
        assert (
            client.get(
                "/api/reports/pdf", headers={"Authorization": f"Bearer {service}"}
            ).status_code
            == 403
        )
        user = jwt.encode(
            {"sub": "owner-a", "kind": "user", "exp": 9999999999},
            "test-secret-long-enough-for-hs256-1234",
            algorithm="HS256",
        )
        response = client.get(
            "/api/reports/pdf", headers={"Authorization": f"Bearer {user}"}
        )
        assert (
            response.status_code == 503
            and response.json()["code"] == "DASHBOARD_NOT_SYNCHRONIZED"
        )


def test_pdf_multipage_contains_last_publication():
    rows = [
        {
            "publication_id": f"publication-{index}",
            "content_id": f"contenido-{index}",
            "state": "published",
            "scheduled_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
            "published_at": None,
        }
        for index in range(160)
    ]
    pdf = render_report(
        report_id=uuid4(),
        from_at=None,
        to_at=None,
        counts={"scheduled": 0, "published": 160, "failed": 0},
        rows=rows,
        generated_at=datetime.now(timezone.utc),
    )
    pages = PdfReader(BytesIO(pdf)).pages
    assert len(pages) > 1
    assert "publication-159" in pages[-1].extract_text()


def test_summary_pdf_route_with_authorized_counts(monkeypatch):
    from dashboard_app.api.routes import reports
    from dashboard_app.api.dashboard_models import DashboardCounts

    monkeypatch.setattr(
        settings, "jwt_secret", "test-secret-long-enough-for-hs256-1234"
    )
    monkeypatch.setattr(settings, "m3_url", "http://m3.test")
    monkeypatch.setattr(settings, "database_url", "")

    async def counts(*args, **kwargs):
        return DashboardCounts(scheduled=2, published=1, failed=1)

    monkeypatch.setattr(reports, "read_counts", counts)
    app = create_app()
    with TestClient(app) as client:
        token = jwt.encode(
            {"sub": "owner-a", "kind": "user", "exp": 9999999999},
            settings.jwt_secret,
            algorithm="HS256",
        )
        response = client.get(
            "/api/reports/pdf?from=2026-12-01&to=2026-12-19",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Correlation-Id": "report-test",
            },
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-correlation-id"] == "report-test"
        text = PdfReader(BytesIO(response.content)).pages[0].extract_text()
        assert "Resumido" in text and "50.0%" in text


class _FakeReportStore:
    def __init__(self):
        self.delivery = None
        self.run_id = uuid4()

    def get_schedule(self, user_id, schedule_id):
        return {
            "period_definition": "previous_day",
            "timezone": "UTC",
            "filters": {},
            "email_delivery_enabled": True,
        }

    def period_for(self, definition, now, tz):
        return now, now

    def create_run(self, *args):
        self.delivery = "pending"
        return self.run_id

    def finish_run(self, user_id, run_id, pdf, error, retention):
        if self.delivery == "pending":
            self.delivery = "blocked"

    def set_delivery(self, user_id, run_id, status, error_code):
        self.delivery = status

    def get_run(self, user_id, run_id):
        return {"id": str(run_id), "delivery_status": self.delivery}


def _run_now_with_email(monkeypatch, port=None):
    from dashboard_app.api.routes import reports

    monkeypatch.setattr(settings, "jwt_secret", "test-secret-long-enough-for-hs256-1234")
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "reports_email_enabled", True)
    monkeypatch.setattr(settings, "reports_scheduler_enabled", False)
    fake = _FakeReportStore()
    monkeypatch.setattr(reports, "require_store", lambda: fake)

    async def generate(*args, **kwargs):
        return b"%PDF-1.4 test"

    monkeypatch.setattr(reports, "generate", generate)
    app = create_app()
    token = jwt.encode(
        {"sub": "owner-a", "kind": "user", "exp": 9999999999},
        settings.jwt_secret,
        algorithm="HS256",
    )
    with TestClient(app) as client:
        if port is not None:
            app.state.report_delivery = port
        response = client.post(
            f"/api/reports/schedules/{uuid4()}/run",
            headers={"Authorization": f"Bearer {token}"},
        )
        metrics = client.get("/metrics").text
    return response, fake, metrics


def test_email_without_delivery_port_is_blocked_not_crashed(monkeypatch):
    response, fake, metrics = _run_now_with_email(monkeypatch)
    assert response.status_code == 201
    assert response.json()["data"]["delivery_status"] == "blocked"
    assert 'pubtube_report_delivery_total{status="blocked"} 1.0' in metrics


def test_email_uses_injected_delivery_port(monkeypatch):
    from dashboard_app.reports_delivery import ReportDeliveryOutcome

    calls = []

    class Port:
        async def deliver_report(self, *, owner_id, run_id, pdf, correlation_id):
            calls.append((owner_id, pdf))
            return ReportDeliveryOutcome("sent")

    response, fake, metrics = _run_now_with_email(monkeypatch, Port())
    assert response.status_code == 201
    assert calls == [("owner-a", b"%PDF-1.4 test")]
    assert response.json()["data"]["delivery_status"] == "sent"
    assert 'pubtube_report_delivery_total{status="sent"} 1.0' in metrics
