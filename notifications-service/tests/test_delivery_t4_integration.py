"""Opt-in integration tests for the notifications worker already in develop."""

import asyncio
import json
import os
import socket
import time
from urllib.parse import urlparse
from uuid import UUID, uuid4

import aio_pika
import psycopg
import pytest

from notifications_app.consumer import NotificationConsumer
from notifications_app.delivery import DeliveryErrorClass, DeliveryResult, DeliveryStatus
from notifications_app.delivery_worker import DeliveryWorker
from notifications_app.migrate import migrate
from notifications_app.repository import NotificationInput, NotificationRepository
from notifications_app.recipients import AuthorizedRecipient
from notifications_app.smtp import SMTPConfig, SMTPProvider

CHANNEL = "email"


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


def _delivery_row(database_url: str, event_id: str) -> tuple[str, int] | None:
    with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT d.status, d.attempts FROM notification_deliveries AS d
               JOIN notifications AS n ON n.id = d.notification_id
               WHERE n.event_id = %s AND d.channel = %s""",
            (event_id, CHANNEL),
        )
        return cursor.fetchone()


def _delete_events(database_url: str, event_ids: list[str]) -> None:
    if not event_ids:
        return
    with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM notifications WHERE event_id = ANY(%s)", (event_ids,))


def _notification_event(event_id: str, owner_id: UUID) -> dict[str, object]:
    return {
        "id": str(uuid4()),
        "type": "m2.notify.requested",
        "version": 1,
        "timestamp": "2026-12-20T12:00:00Z",
        "correlationId": str(uuid4()),
        "source": "module-2",
        "payload": {"notificationId": event_id, "ownerId": str(owner_id)},
    }


class FixtureResolver:
    """Synthetic M2 resolver; it does not assert a production M2 contract."""

    def __init__(self, event_id: str, owner_id: UUID):
        self.event_id = event_id
        self.owner_id = owner_id

    async def __call__(self, envelope):
        return NotificationInput(
            event_id=self.event_id,
            recipient=self.owner_id,
            channel="in-app",
            subject="T4 synthetic publication",
            body="A test publication was processed.",
        )


class CommitBeforeAck:
    """Assert both notification and delivery rows are committed before ACK."""

    def __init__(self, message, database_url: str, event_id: str):
        self.message = message
        self.database_url = database_url
        self.event_id = event_id
        self.checked_committed = False

    def __getattr__(self, name):
        return getattr(self.message, name)

    async def ack(self):
        count = await asyncio.to_thread(self._count_rows)
        if count != (1, 1):
            raise AssertionError("notification and delivery rows must commit before RabbitMQ ACK")
        self.checked_committed = True
        await self.message.ack()

    def _count_rows(self) -> tuple[int, int]:
        with psycopg.connect(self.database_url) as connection, connection.cursor() as cursor:
            cursor.execute(
                """SELECT count(DISTINCT n.id), count(d.notification_id)
                   FROM notifications AS n
                   LEFT JOIN notification_deliveries AS d
                     ON d.notification_id = n.id AND d.channel = %s
                   WHERE n.event_id = %s""",
                (CHANNEL, self.event_id),
            )
            return cursor.fetchone()


def test_t4_rabbit_redelivery_is_idempotent_and_ack_follows_postgres_commit():
    database_url = _database_url()
    rabbit_url = _rabbit_url()
    migrate(database_url)
    event_id = f"t4-rabbit-{uuid4()}"
    owner_id = uuid4()
    queue_name = f"t4.m4.notifications.{uuid4().hex}"
    observed: asyncio.Queue = asyncio.Queue()
    consumer = NotificationConsumer(
        rabbit_url,
        queue_name,
        NotificationRepository(database_url),
        FixtureResolver(event_id, owner_id),
    )
    consumer.delivery_channels = (CHANNEL,)

    async def run():
        connection = await aio_pika.connect_robust(rabbit_url)
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=1)
        # RabbitMQ 4 rejects transient non-exclusive queues; this queue is scoped
        # to this test connection and is removed when it closes.
        queue = await channel.declare_queue(
            queue_name, durable=False, exclusive=True, auto_delete=True
        )

        async def callback(message):
            wrapped = CommitBeforeAck(message, database_url, event_id)
            try:
                await consumer.handle(wrapped)
            except Exception as exc:
                await observed.put(exc)
            else:
                await observed.put(wrapped.checked_committed)

        consumer_tag = await queue.consume(callback, no_ack=False)
        body = json.dumps(_notification_event(event_id, owner_id)).encode()
        try:
            for _ in range(2):
                await channel.default_exchange.publish(
                    aio_pika.Message(body=body, content_type="application/json"),
                    routing_key=queue_name,
                    mandatory=True,
                )
            outcomes = [
                await asyncio.wait_for(observed.get(), timeout=15) for _ in range(2)
            ]
            errors = [item for item in outcomes if isinstance(item, Exception)]
            assert not errors, f"consumer callback failed: {errors!r}"
            assert outcomes == [True, True]
            assert _delivery_row(database_url, event_id) == ("pending", 0)
        finally:
            await queue.cancel(consumer_tag)
            await queue.delete(if_unused=False, if_empty=False)
            await channel.close()
            await connection.close()

    try:
        asyncio.run(run())
    finally:
        _delete_events(database_url, [event_id])


class FixtureRecipientResolver:
    async def resolve(self, user_id: UUID, *, correlation_id: str | None = None):
        return AuthorizedRecipient(
            user_id=user_id,
            email=f"t4-{user_id.hex}@localhost.test",
            source="t4-synthetic-recipient",
        )


class FixtureStateTransitionProvider:
    def __init__(self, transient_id: str, permanent_id: str):
        self.transient_id = transient_id
        self.permanent_id = permanent_id
        self.transient_attempts = 0

    async def deliver(self, message):
        if message.event_id == self.transient_id:
            self.transient_attempts += 1
            if self.transient_attempts == 1:
                return DeliveryResult(
                    DeliveryStatus.FAILED,
                    error_class=DeliveryErrorClass.TRANSIENT,
                    error_code="SMTP_TEMPORARY",
                    retry_after_seconds=0.01,
                )
            return DeliveryResult(DeliveryStatus.SENT, provider_message_id="t4-recovered")
        if message.event_id == self.permanent_id:
            return DeliveryResult(
                DeliveryStatus.FAILED,
                error_class=DeliveryErrorClass.PERMANENT,
                error_code="SMTP_PERMANENT",
            )
        return DeliveryResult(
            DeliveryStatus.FAILED,
            error_class=DeliveryErrorClass.PERMANENT,
            error_code="UNEXPECTED_TEST_EVENT",
        )


def _store_email(database_url: str, event_id: str, owner_id: UUID) -> None:
    inserted = NotificationRepository(database_url).store(
        NotificationInput(
            event_id=event_id,
            recipient=owner_id,
            channel="in-app",
            subject="T4 synthetic delivery",
            body="A test delivery was processed.",
        ),
        delivery_channels=(CHANNEL,),
    )
    assert inserted


def _worker(database_url: str, provider) -> DeliveryWorker:
    return DeliveryWorker(
        database_url,
        {CHANNEL: provider},
        FixtureRecipientResolver(),
        max_attempts=3,
    )


def test_t4_postgres_persists_retry_failure_and_worker_restart():
    database_url = _database_url()
    migrate(database_url)
    transient_id = f"t4-transient-{uuid4()}"
    permanent_id = f"t4-permanent-{uuid4()}"
    event_ids = [transient_id, permanent_id]
    owner_id = uuid4()
    _store_email(database_url, transient_id, owner_id)
    _store_email(database_url, permanent_id, owner_id)

    provider = FixtureStateTransitionProvider(transient_id, permanent_id)
    try:
        worker = _worker(database_url, provider)
        assert worker.deliver_next()
        assert worker.deliver_next()
        assert not worker.deliver_next()
        assert _delivery_row(database_url, transient_id) == ("pending", 1)
        assert _delivery_row(database_url, permanent_id) == ("failed", 1)

        # Make only the persisted transient row due, then recreate the worker to
        # represent a process restart between attempts.
        with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
            cursor.execute(
                """UPDATE notification_deliveries AS d SET next_attempt_at = now()
                   FROM notifications AS n
                   WHERE n.id = d.notification_id AND n.event_id = %s AND d.channel = %s""",
                (transient_id, CHANNEL),
            )

        restarted_worker = _worker(database_url, provider)
        assert restarted_worker.deliver_next()
        assert not restarted_worker.deliver_next()
        assert _delivery_row(database_url, transient_id) == ("sent", 2)
        assert _delivery_row(database_url, permanent_id) == ("failed", 1)
    finally:
        _delete_events(database_url, event_ids)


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


def test_t4_worker_sends_only_to_mailpit_and_persists_sent():
    database_url = _database_url()
    host, port = _mailpit_endpoint()
    migrate(database_url)
    event_id = f"t4-mailpit-{uuid4()}"
    owner_id = uuid4()
    _store_email(database_url, event_id, owner_id)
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

    try:
        worker = _worker(database_url, provider)
        assert worker.deliver_next()
        assert _delivery_row(database_url, event_id) == ("sent", 1)
    finally:
        _delete_events(database_url, [event_id])
