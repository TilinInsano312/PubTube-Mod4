"""Email delivery of report PDFs (US-D9) without a real SMTP server."""

import asyncio
import json
import smtplib
from types import SimpleNamespace
from uuid import uuid4

from dashboard_app.main import create_app
from dashboard_app.reports_delivery import (
    SmtpConfig,
    SmtpReportDelivery,
    build_delivery,
    parse_destinations,
)

OWNER = "fbdee824-819e-42ba-b086-099c87f98267"
CONFIG = SmtpConfig(host="smtp.example.com", from_email="pubtube@example.com")


def deliver(delivery, owner=OWNER):
    return asyncio.run(
        delivery.deliver_report(owner_id=owner, run_id=uuid4(), pdf=b"%PDF-1.4 x", correlation_id="c-1")
    )


def test_sends_pdf_attachment_to_configured_owner():
    sent = []
    delivery = SmtpReportDelivery(CONFIG, {OWNER: "ana@example.com"}, sender=lambda c, m: sent.append(m))
    outcome = deliver(delivery)
    assert outcome.status == "sent" and outcome.error_code is None
    message = sent[0]
    assert message["To"] == "ana@example.com"
    assert message["X-Correlation-Id"] == "c-1"
    attachment = next(message.iter_attachments())
    assert attachment.get_content_type() == "application/pdf"
    assert attachment.get_content() == b"%PDF-1.4 x"


def test_unknown_owner_is_blocked_and_nothing_is_sent():
    sent = []
    delivery = SmtpReportDelivery(CONFIG, {OWNER: "ana@example.com"}, sender=lambda c, m: sent.append(m))
    outcome = deliver(delivery, owner=str(uuid4()))
    assert (outcome.status, outcome.error_code) == ("blocked", "RECIPIENT_UNAVAILABLE")
    assert sent == []


def test_smtp_error_is_reported_as_failed():
    def boom(config, message):
        raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    outcome = deliver(SmtpReportDelivery(CONFIG, {OWNER: "ana@example.com"}, sender=boom))
    assert (outcome.status, outcome.error_code) == ("failed", "SMTP_ERROR")


def test_missing_smtp_settings_block_delivery():
    outcome = deliver(SmtpReportDelivery(SmtpConfig(host=""), {OWNER: "ana@example.com"}))
    assert (outcome.status, outcome.error_code) == ("blocked", "EMAIL_NOT_CONFIGURED")


def test_parse_destinations_rejects_wildcards_and_invalid_entries():
    raw = json.dumps({"*": "team@example.com", OWNER.upper(): "ana@example.com", str(uuid4()): "bad\nheader@x"})
    parsed = parse_destinations(raw)
    assert parsed == {OWNER: "ana@example.com"}
    assert parse_destinations("not json") == {}


def test_build_delivery_disabled_returns_none():
    assert build_delivery(SimpleNamespace(reports_email_enabled=False)) is None


def test_metric_counter_no_longer_shadows_delivery_port():
    app = create_app()
    assert hasattr(app.state, "report_delivery_total")
    assert not hasattr(app.state.report_delivery, "labels")
