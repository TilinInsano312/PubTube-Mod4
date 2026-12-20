import os
from unittest.mock import AsyncMock
from uuid import uuid4

import psycopg
import pytest

from notifications_app.delivery import DeliveryErrorClass, DeliveryResult, DeliveryStatus
from notifications_app.delivery_destinations import ConfiguredDestinations
from notifications_app.delivery_worker import DeliveryWorker, delivery_state
from notifications_app.migrate import migrate
from notifications_app.repository import NotificationInput, NotificationRepository
from notifications_app.webhook import WebhookConfig


def test_retry_respects_provider_delay_and_attempt_limit():
    transient = DeliveryResult(
        DeliveryStatus.FAILED, error_class=DeliveryErrorClass.TRANSIENT, retry_after_seconds=90,
    )
    assert delivery_state(transient, 1, 3) == ("pending", 90)
    assert delivery_state(transient, 3, 3) == ("failed", 0)
    assert delivery_state(DeliveryResult(DeliveryStatus.REJECTED), 1, 3) == ("failed", 0)


def test_outbox_retries_only_the_failed_channel():
    url = os.getenv("M4_TEST_DATABASE_URL")
    if not url:
        pytest.skip("disposable PostgreSQL required")
    from urllib.parse import urlparse

    parsed = urlparse(url)
    assert parsed.hostname in {"localhost", "127.0.0.1"} and parsed.path == "/m4_isolated_test"
    migrate(url)
    item = NotificationInput(event_id=str(uuid4()), recipient=uuid4(), channel="in_app", subject="Test", body="Test")
    repository = NotificationRepository(url)
    channels = ("email", "discord")
    assert repository.store(item, delivery_channels=channels)
    assert not repository.store(item, delivery_channels=channels)
    success = DeliveryResult(DeliveryStatus.SENT)
    transient = DeliveryResult(DeliveryStatus.FAILED, error_class=DeliveryErrorClass.TRANSIENT)
    email = AsyncMock()
    email.deliver.return_value = success
    discord = AsyncMock()
    discord.deliver.side_effect = [transient, success]
    worker = DeliveryWorker(url, {"email": email, "discord": discord}, ConfiguredDestinations(
        {str(item.recipient): {"email": "test@example.test"}}, WebhookConfig.from_env({}),
    ))
    with psycopg.connect(url) as connection:
        try:
            assert worker.deliver_next()
            assert worker.deliver_next()
            assert not worker.deliver_next()
            connection.execute("""
                UPDATE notification_deliveries SET next_attempt_at = now()
                WHERE channel = 'discord' AND notification_id IN
                    (SELECT id FROM notifications WHERE event_id = %s)
            """, (item.event_id,))
            connection.commit()
            assert worker.deliver_next()
            assert not worker.deliver_next()
            assert email.deliver.await_count == 1
            assert discord.deliver.await_count == 2
        finally:
            connection.execute("DELETE FROM notifications WHERE event_id = %s", (item.event_id,))
            connection.commit()
