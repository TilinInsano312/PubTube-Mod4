"""Optional outbox integration tests against the disposable M4 PostgreSQL database."""

import os
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import pytest

try:
    import psycopg
except ImportError:  # The service runtime declares the optional local test dependency.
    psycopg = None

from notifications_app.delivery_outbox import DeliveryIntent, DeliveryOutboxRepository


@pytest.fixture
def outbox():
    if psycopg is None:
        pytest.skip("psycopg is not installed")
    url = os.getenv("M4_TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("M4_TEST_DATABASE_URL is not set; no database was modified")
    parsed = urlparse(url)
    if parsed.path != "/m4_isolated_test" or parsed.hostname not in {"localhost", "127.0.0.1"}:
        pytest.fail("integration tests require the dedicated m4_isolated_test database")

    migration = Path(__file__).parents[1] / "notifications_app/migrations/003_notification_deliveries.sql"
    with psycopg.connect(url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(migration.read_text(encoding="utf-8"))
    yield DeliveryOutboxRepository(url), url


def test_postgres_outbox_is_idempotent_and_recovers_retry_state(outbox):
    repository, url = outbox
    notification_id, recipient_id = uuid4(), uuid4()
    email = DeliveryIntent(
        id=uuid4(), notification_id=notification_id, recipient_id=recipient_id,
        channel="email", event_type="publish.completed",
        payload={"contentId": "test-content", "youtubeVideoId": "test-video", "publishedAt": "now"},
        correlation_id="outbox-integration-test",
    )
    webhook = DeliveryIntent(
        id=uuid4(), notification_id=notification_id, recipient_id=recipient_id,
        channel="webhook:discord", event_type="publish.completed",
        payload=dict(email.payload), correlation_id="outbox-integration-test",
    )
    try:
        assert repository.enqueue_many([email, webhook]) == 2
        assert repository.enqueue_many([email, webhook]) == 0

        claimed = repository.claim_due(limit=10, lease_seconds=30)
        assert {item.channel for item in claimed} == {"email", "webhook:discord"}
        first = next(item for item in claimed if item.channel == "email")
        assert first.attempt_count == 1
        assert repository.schedule_retry(first.id, 0, "RATE_LIMITED")

        retried = repository.claim_due(limit=10, lease_seconds=30)
        second = next(item for item in retried if item.id == first.id)
        assert second.attempt_count == 2
        assert repository.mark_sent(second.id, "provider-accepted")
        assert not repository.mark_failed(second.id, "late-failure")
    finally:
        with psycopg.connect(url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM notification_deliveries WHERE notification_id = %s",
                    (notification_id,),
                )
