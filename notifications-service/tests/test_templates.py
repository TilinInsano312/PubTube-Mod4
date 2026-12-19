from uuid import uuid4

import pytest

from notifications_app.recipients import AuthorizedDeliveryIdentity, AuthorizedRecipient
from notifications_app.templates import (
    InvalidNotificationPayload,
    UnsupportedNotificationEvent,
    render_event_notification,
)


@pytest.fixture
def recipient():
    return AuthorizedRecipient(uuid4(), "owner@example.test", "test-resolver")


@pytest.mark.parametrize(
    ("event_type", "payload", "subject", "body_fragment"),
    [
        (
            "publish.scheduled",
            {"contentId": "content-1", "scheduleAt": "2026-12-20T10:00:00Z", "timezone": "UTC"},
            "Publicación programada",
            "2026-12-20T10:00:00Z (UTC)",
        ),
        (
            "publish.completed",
            {"contentId": "content-1", "youtubeVideoId": "video-1", "publishedAt": "2026-12-20T10:00:00Z"},
            "Publicación completada",
            "video-1",
        ),
        (
            "publish.failed",
            {"contentId": "content-1", "errorCode": "UPLOAD_FAILED", "attempt": 2, "reason": "private detail"},
            "Error al publicar",
            "Intento: 2",
        ),
        (
            "publish.failed",
            {"contentId": "content-1", "errorCode": "PUBLISH_FAILED", "attempt": 0, "reason": "private detail"},
            "Publicación vencida",
            "antes de su vencimiento",
        ),
    ],
)
def test_render_documented_publication_events(recipient, event_type, payload, subject, body_fragment):
    message = render_event_notification(
        event_type,
        payload,
        recipient,
        event_id="stable-event-1",
        correlation_id="corr-1",
    )

    assert message.recipient is recipient
    assert message.subject == subject
    assert body_fragment in message.text_body
    assert message.event_id == "stable-event-1"
    assert message.correlation_id == "corr-1"
    assert message.html_body.startswith("<p>")
    if event_type == "publish.failed":
        assert "private detail" not in message.text_body
        assert "private detail" not in message.html_body


def test_html_output_escapes_untrusted_payload_fields(recipient):
    message = render_event_notification(
        "publish.completed",
        {"contentId": "<script>", "youtubeVideoId": "v&1", "publishedAt": "now"},
        recipient,
        event_id="event-1",
    )

    assert "&lt;script&gt;" in message.html_body
    assert "v&amp;1" in message.html_body
    assert "<script>" not in message.html_body


def test_unknown_event_type_fails_closed(recipient):
    with pytest.raises(UnsupportedNotificationEvent):
        render_event_notification("notify.team", {}, recipient, event_id="event-1")


@pytest.mark.parametrize(
    ("event_type", "payload"),
    [
        ("publish.scheduled", {"contentId": "x", "scheduleAt": "", "timezone": "UTC"}),
        ("publish.completed", {"contentId": "x", "youtubeVideoId": "v", "publishedAt": "\n"}),
        ("publish.failed", {"contentId": "x", "errorCode": "failed", "attempt": True}),
        ("publish.failed", {"contentId": "x", "errorCode": "failed", "attempt": -1}),
    ],
)
def test_invalid_documented_payload_is_rejected(recipient, event_type, payload):
    with pytest.raises(InvalidNotificationPayload):
        render_event_notification(event_type, payload, recipient, event_id="event-1")


def test_missing_stable_event_id_is_rejected(recipient):
    with pytest.raises(InvalidNotificationPayload):
        render_event_notification("publish.completed", {}, recipient, event_id=" ")


def test_templates_support_channel_neutral_authorized_identity():
    recipient = AuthorizedDeliveryIdentity(uuid4(), "authorized-owner-source")

    message = render_event_notification(
        "publish.completed",
        {"contentId": "content-1", "youtubeVideoId": "video-1", "publishedAt": "now"},
        recipient,
        event_id="stable-notification-1",
    )

    assert message.recipient is recipient
