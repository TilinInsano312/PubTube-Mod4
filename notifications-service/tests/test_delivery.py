import asyncio
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from notifications_app.consumer import EventEnvelope
from notifications_app.delivery import DeliveryFailure, EmailDelivery, WebhookDelivery
from notifications_app.publication_notifications import resolve
from notifications_app.repository import Notification


def notification():
    return Notification(
        id=uuid4(), recipient=uuid4(), channel="in_app", subject="Publicación completada",
        body="Una publicación terminó correctamente.", read=False, created_at=datetime.now(timezone.utc),
    )


def test_email_sends_to_configured_owner_over_starttls():
    item = notification()
    sender = EmailDelivery({item.recipient: "test@example.test"}, "smtp.example.test", 587, "pubtube@example.test")
    with patch("notifications_app.delivery.smtplib.SMTP") as smtp:
        client = smtp.return_value.__enter__.return_value
        sender(item)
        client.starttls.assert_called_once()
        message = client.send_message.call_args.args[0]
        assert message["To"] == "test@example.test"
        assert message["Subject"] == "PubTube · Publicación completada"


@pytest.mark.parametrize(("status", "retryable"), [(429, True), (503, True), (400, False)])
def test_webhook_retry_classification(status, retryable):
    sender = WebhookDelivery("https://discord.com/api/webhooks/test", "discord")
    with patch("notifications_app.delivery.httpx.post", return_value=httpx.Response(status)) as post:
        with pytest.raises(DeliveryFailure) as failure:
            sender(notification())
        assert failure.value.retryable is retryable
        assert post.call_args.kwargs["json"]["allowed_mentions"] == {"parse": []}


def test_resolver_uses_only_configured_event_and_verified_owner_format(monkeypatch):
    monkeypatch.setenv("NOTIFICATIONS_PUBLICATION_EVENTS", "publish.completed")
    owner = uuid4()
    event = EventEnvelope(
        id=str(uuid4()), type="publish.completed", version=1,
        timestamp=datetime.now(timezone.utc), correlationId=str(uuid4()), source="module-3",
        payload={"ownerId": str(owner), "email": "ignored@example.test"},
    )
    assert asyncio.run(resolve(event)).recipient == owner
    assert asyncio.run(resolve(event.model_copy(update={"source": "untrusted"}))) is None
    assert asyncio.run(resolve(event.model_copy(update={"payload": {}}))) is None


def test_outbox_retries_one_channel_without_resending_the_other():
    import os
    from unittest.mock import Mock

    import psycopg

    from notifications_app.delivery import DeliveryWorker
    from notifications_app.migrate import migrate
    from notifications_app.repository import NotificationInput, NotificationRepository

    url = os.getenv("M4_TEST_DATABASE_URL")
    if not url:
        pytest.skip("disposable database required")
    from urllib.parse import urlsplit
    parsed = urlsplit(url)
    assert parsed.hostname in {"localhost", "127.0.0.1", "pg", "postgres"} and parsed.path.endswith("_test")
    migrate(url)
    repository = NotificationRepository(url)
    item = NotificationInput(event_id=str(uuid4()), recipient=uuid4(), channel="in_app", subject="Test", body="Test")
    kwargs = {"delivery_channels": ("email", "webhook")}
    assert repository.store(item, **kwargs)
    assert not repository.store(item, **kwargs)
    email = Mock()
    webhook = Mock(side_effect=[DeliveryFailure(retryable=True), None])
    with psycopg.connect(url) as connection:
        try:
            worker = DeliveryWorker(url, {"email": email, "webhook": webhook})
            assert worker.deliver_next()
            assert worker.deliver_next()
            assert not worker.deliver_next()
            connection.execute("""
                UPDATE notification_deliveries SET next_attempt_at = now()
                WHERE channel = 'webhook' AND notification_id IN
                    (SELECT id FROM notifications WHERE event_id = %s)
            """, (item.event_id,))
            connection.commit()
            restarted = DeliveryWorker(url, {"email": email, "webhook": webhook})
            assert restarted.deliver_next()
            assert not restarted.deliver_next()
            assert email.call_count == 1
            assert webhook.call_count == 2
        finally:
            connection.execute("DELETE FROM notifications WHERE event_id = %s", (item.event_id,))
            connection.commit()
