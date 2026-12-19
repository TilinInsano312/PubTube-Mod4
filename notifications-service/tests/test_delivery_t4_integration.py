"""Optional T4 pipeline tests; only connect to isolated loopback services."""

import asyncio
import json
import os
import socket
import time
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID, uuid4

import aio_pika
import psycopg
import pytest

from notifications_app.delivery import DeliveryErrorClass, DeliveryResult, DeliveryStatus
from notifications_app.delivery_outbox import DeliveryIntent, DeliveryOutboxRepository
from notifications_app.delivery_worker import DeliveryDispatcher, DeliveryIngestor
from notifications_app.recipients import AuthorizedRecipient
from notifications_app.retry import DeliveryRetryPolicy
from notifications_app.smtp import SMTPConfig, SMTPProvider

CHANNEL = "email"
OWNER_ID = UUID("9e321075-7281-49cf-a519-e6ee2c0431f2")


def _database_url() -> str:
    url = os.getenv("M4_TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("set M4_TEST_DATABASE_URL to the disposable m4_isolated_test database")
    parsed = urlparse(url)
    if parsed.scheme not in {"postgres", "postgresql"}:
        pytest.fail("T4 integration tests require a PostgreSQL URL")
    if parsed.path != "/m4_isolated_test" or parsed.hostname not in {"localhost", "127.0.0.1"}:
        pytest.fail("T4 tests refuse non-local or non-dedicated PostgreSQL databases")
    return url


def _rabbit_url() -> str:
    url = os.getenv("M4_TEST_RABBIT_URL", "")
    if not url:
        pytest.skip("set M4_TEST_RABBIT_URL to the disposable local RabbitMQ service")
    parsed = urlparse(url)
    if parsed.scheme not in {"amqp", "amqps"} or parsed.hostname not in {"localhost", "127.0.0.1"}:
        pytest.fail("T4 tests refuse non-local RabbitMQ endpoints")
    return url


def _apply_outbox_migration(database_url: str) -> None:
    migration = Path(__file__).parents[1] / "notifications_app/migrations/003_notification_deliveries.sql"
    with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
        cursor.execute(migration.read_text(encoding="utf-8"))


def _delete_notifications(database_url: str, notification_ids: list[UUID]) -> None:
    if not notification_ids:
        return
    with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM notification_deliveries WHERE notification_id = ANY(%s)",
            (notification_ids,),
        )


def _delivery_row(database_url: str, notification_id: UUID) -> tuple[str, int] | None:
    with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
        cursor.execute(
            "SELECT status, attempt_count FROM notification_deliveries WHERE notification_id = %s",
            (notification_id,),
        )
        return cursor.fetchone()


def _command(notification_id: UUID, owner_id: UUID = OWNER_ID) -> dict[str, object]:
    return {
        "id": str(uuid4()),
        "type": "m2.notify.requested",
        "version": 1,
        "timestamp": "2026-12-18T12:00:00Z",
        "correlationId": str(uuid4()),
        # Explicit T4 fixture, not evidence that M2 authenticates this field.
        "source": "module-2",
        "payload": {
            "notificationId": str(notification_id),
            "reason": "publish.completed",
            "publication": {
                "ownerId": str(owner_id),
                "contentId": "t4-synthetic-content",
                "youtubeVideoId": "t4-synthetic-video",
                "publishedAt": "2026-12-18T12:00:00Z",
            },
        },
    }


class FixtureM2TrustPolicy:
    async def verify(self, envelope):
        return envelope.get("source") == "module-2"


class FixtureEmailPlanner:
    async def channels_for(self, notification):
        return [CHANNEL]


class CommitBeforeAck:
    def __init__(self, message, database_url: str, notification_id: UUID):
        self.message = message
        self.body = message.body
        self.database_url = database_url
        self.notification_id = notification_id
        self.checked_committed = False

    async def ack(self):
        count = await asyncio.to_thread(self._count_rows)
        if count != 1:
            raise AssertionError("outbox row must commit before RabbitMQ ACK")
        self.checked_committed = True
        await self.message.ack()

    def _count_rows(self) -> int:
        with psycopg.connect(self.database_url) as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM notification_deliveries WHERE notification_id = %s",
                (self.notification_id,),
            )
            return cursor.fetchone()[0]


def test_t4_rabbit_redelivery_is_idempotent_and_ack_follows_postgres_commit():
    database_url = _database_url()
    rabbit_url = _rabbit_url()
    _apply_outbox_migration(database_url)
    notification_id = uuid4()
    queue_name = f"t4.m4.notifications.{uuid4().hex}"
    observed: asyncio.Queue = asyncio.Queue()

    async def run():
        connection = await aio_pika.connect_robust(rabbit_url)
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=1)
        queue = await channel.declare_queue(queue_name, durable=False, auto_delete=True)
        ingestor = DeliveryIngestor(
            DeliveryOutboxRepository(database_url), FixtureEmailPlanner(), FixtureM2TrustPolicy()
        )

        async def callback(message):
            wrapped = CommitBeforeAck(message, database_url, notification_id)
            try:
                result = await ingestor.handle(wrapped)
            except Exception as exc:
                await observed.put(exc)
            else:
                await observed.put((result, wrapped.checked_committed))

        consumer_tag = await queue.consume(callback, no_ack=False)
        body = json.dumps(_command(notification_id)).encode()
        try:
            for _ in range(2):
                await channel.default_exchange.publish(
                    aio_pika.Message(body=body, content_type="application/json"),
                    routing_key=queue_name,
                    mandatory=True,
                )
            outcomes = [
                await asyncio.wait_for(observed.get(), timeout=15)
                for _ in range(2)
            ]
            errors = [item for item in outcomes if isinstance(item, Exception)]
            assert not errors, f"consumer callback failed: {errors!r}"
            results = [item[0] for item in outcomes]
            assert all(item[1] for item in outcomes)
            assert sum(item.inserted for item in results) == 1
            assert all(item.planned == 1 for item in results)
        finally:
            await queue.cancel(consumer_tag)
            await queue.delete(if_unused=False, if_empty=False)
            await channel.close()
            await connection.close()

    try:
        asyncio.run(run())
        assert _delivery_row(database_url, notification_id) == ("pending", 0)
    finally:
        _delete_notifications(database_url, [notification_id])


class FixtureDestinationResolver:
    def __init__(self, unauthorized_owner: UUID | None = None):
        self.unauthorized_owner = unauthorized_owner

    async def resolve(self, recipient_id, channel, *, correlation_id):
        if recipient_id == self.unauthorized_owner:
            return None
        return AuthorizedRecipient(
            user_id=recipient_id,
            email=f"t4-{recipient_id.hex}@localhost.test",
            source="t4-synthetic-recipient",
        )


class FixtureStateTransitionProvider:
    def __init__(self, transient_id: UUID, permanent_id: UUID):
        self.transient_id = str(transient_id)
        self.permanent_id = str(permanent_id)
        self.transient_attempts = 0

    async def deliver(self, message):
        if message.event_id == self.transient_id:
            self.transient_attempts += 1
            if self.transient_attempts == 1:
                return DeliveryResult(
                    status=DeliveryStatus.FAILED,
                    error_class=DeliveryErrorClass.TRANSIENT,
                    error_code="SMTP_TEMPORARY",
                    retry_after_seconds=0.01,
                )
            return DeliveryResult(status=DeliveryStatus.SENT, provider_message_id="t4-recovered")
        if message.event_id == self.permanent_id:
            return DeliveryResult(
                status=DeliveryStatus.FAILED,
                error_class=DeliveryErrorClass.PERMANENT,
                error_code="SMTP_PERMANENT",
            )
        return DeliveryResult(
            status=DeliveryStatus.FAILED,
            error_class=DeliveryErrorClass.PERMANENT,
            error_code="UNEXPECTED_TEST_EVENT",
        )


def test_t4_postgres_persists_transient_permanent_and_restart_recovery():
    database_url = _database_url()
    _apply_outbox_migration(database_url)
    repository = DeliveryOutboxRepository(database_url)
    transient_id, permanent_id = uuid4(), uuid4()
    notification_ids = [transient_id, permanent_id]
    recipient_id = uuid4()
    payload = {
        "contentId": "t4-state-content",
        "youtubeVideoId": "t4-state-video",
        "publishedAt": "2026-12-18T12:00:00Z",
    }
    intents = [
        DeliveryIntent(
            id=uuid4(), notification_id=notification_id, recipient_id=recipient_id,
            channel=CHANNEL, event_type="publish.completed", payload=payload,
            correlation_id=str(uuid4()),
        )
        for notification_id in notification_ids
    ]
    assert repository.enqueue_many(intents) == 2
    provider = FixtureStateTransitionProvider(transient_id, permanent_id)
    dispatcher = DeliveryDispatcher(
        repository,
        FixtureDestinationResolver(),
        {CHANNEL: provider},
        DeliveryRetryPolicy(max_attempts=3, base_delay_seconds=0.02, max_delay_seconds=0.02),
    )

    async def run():
        first = await dispatcher.dispatch_due(limit=10, lease_seconds=5)
        assert first.claimed == 2
        assert first.retry_scheduled == 1
        assert first.failed == 1
        assert _delivery_row(database_url, transient_id) == ("retry_wait", 1)
        assert _delivery_row(database_url, permanent_id) == ("failed", 1)

        # Recreate the repository/dispatcher to simulate a worker process restart.
        await asyncio.sleep(0.04)
        restarted_repository = DeliveryOutboxRepository(database_url)
        restarted = DeliveryDispatcher(
            restarted_repository,
            FixtureDestinationResolver(),
            {CHANNEL: provider},
            DeliveryRetryPolicy(max_attempts=3, base_delay_seconds=0.02, max_delay_seconds=0.02),
        )
        recovered = await restarted.dispatch_due(limit=10, lease_seconds=5)
        assert recovered.claimed == recovered.sent == 1
        assert _delivery_row(database_url, transient_id) == ("sent", 2)
        assert _delivery_row(database_url, permanent_id) == ("failed", 1)

        # Simulate a worker dying while holding a lease; a fresh repository
        # cannot claim it early, but can recover it after the lease expires.
        lease_id = uuid4()
        notification_ids.append(lease_id)
        lease_intent = DeliveryIntent(
            id=uuid4(), notification_id=lease_id, recipient_id=recipient_id,
            channel=CHANNEL, event_type="publish.completed", payload=payload,
            correlation_id=str(uuid4()),
        )
        assert restarted_repository.enqueue_many([lease_intent]) == 1
        initial_claim = restarted_repository.claim_due(limit=1, lease_seconds=0.05)
        claimed_lease = next(item for item in initial_claim if item.id == lease_intent.id)
        assert claimed_lease.attempt_count == 1

        after_crash = DeliveryOutboxRepository(database_url)
        assert all(item.id != lease_intent.id for item in after_crash.claim_due(limit=10))
        await asyncio.sleep(0.08)
        reclaimed = after_crash.claim_due(limit=10, lease_seconds=5)
        recovered_lease = next(item for item in reclaimed if item.id == lease_intent.id)
        assert recovered_lease.attempt_count == 2
        assert after_crash.mark_failed(recovered_lease.id, "t4_worker_restart_fixture")

    try:
        asyncio.run(run())
    finally:
        _delete_notifications(database_url, notification_ids)


def _mailpit_endpoint() -> tuple[str, int]:
    if os.getenv("M4_MAILPIT_TEST_ENABLED", "false").lower() != "true":
        pytest.skip("set M4_MAILPIT_TEST_ENABLED=true to use the disposable Mailpit service")
    host = os.getenv("M4_MAILPIT_SMTP_HOST", "127.0.0.1").lower()
    port = int(os.getenv("M4_MAILPIT_SMTP_PORT", "1026"))
    if host == "mailpit":
        valid = port == 1025
    else:
        valid = host in {"127.0.0.1", "localhost", "::1"} and port in {1025, 1026}
    if not valid:
        pytest.fail("T4 mail delivery permits only local Mailpit SMTP ports 1025 or 1026")

    deadline = time.monotonic() + 10
    while True:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return host, port
        except OSError:
            if time.monotonic() >= deadline:
                pytest.fail("local Mailpit SMTP did not become ready")
            time.sleep(0.1)


def test_t4_postgres_dispatch_sends_only_to_mailpit_and_persists_sent():
    database_url = _database_url()
    host, port = _mailpit_endpoint()
    _apply_outbox_migration(database_url)
    repository = DeliveryOutboxRepository(database_url)
    notification_id, recipient_id = uuid4(), uuid4()
    intent = DeliveryIntent(
        id=uuid4(), notification_id=notification_id, recipient_id=recipient_id,
        channel=CHANNEL, event_type="publish.completed",
        payload={
            "contentId": "t4-mailpit-content",
            "youtubeVideoId": "t4-mailpit-video",
            "publishedAt": "2026-12-18T12:00:00Z",
        },
        correlation_id=str(uuid4()),
    )
    assert repository.enqueue_many([intent]) == 1
    provider = SMTPProvider(
        SMTPConfig(
            enabled=True,
            host=host,
            port=port,
            from_email="no-reply@localhost.test",
            from_name="PubTube T4 local test",
            use_tls=False,
            use_ssl=False,
            timeout_seconds=3,
        )
    )
    dispatcher = DeliveryDispatcher(
        repository, FixtureDestinationResolver(), {CHANNEL: provider}
    )

    try:
        summary = asyncio.run(dispatcher.dispatch_due(limit=1))
        assert summary.claimed == summary.sent == 1
        assert _delivery_row(database_url, notification_id) == ("sent", 1)
    finally:
        _delete_notifications(database_url, [notification_id])
