"""Optional broker + database test. Use only disposable infrastructure."""
import asyncio
import os
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import aio_pika
import psycopg
import pytest

from notifications_app.consumer import NotificationConsumer
from notifications_app.repository import NotificationInput, NotificationRepository


def test_real_broker_to_postgres():
    broker = os.getenv("M4_TEST_RABBIT_URL", "")
    database = os.getenv("M4_TEST_DATABASE_URL", "")
    if not broker or not database:
        pytest.skip("disposable RabbitMQ and PostgreSQL URLs are required")
    database_target = urlparse(database)
    if database_target.path != "/m4_isolated_test" or database_target.hostname not in {"localhost", "127.0.0.1", "pg", "postgres"}:
        pytest.fail("integration tests require the dedicated m4_isolated_test database")
    if urlparse(broker).hostname not in {"localhost", "127.0.0.1", "rabbit", "rabbitmq"}:
        pytest.fail("integration tests require an isolated RabbitMQ host")
    migration = (Path(__file__).parents[1] / "notifications_app/migrations/001_notifications.sql").read_text()
    migration = migration.replace("CREATE TABLE notifications", "CREATE TABLE IF NOT EXISTS notifications")
    migration = migration.replace("CREATE INDEX notifications", "CREATE INDEX IF NOT EXISTS notifications")
    with psycopg.connect(database) as connection:
        connection.execute(migration)

    async def run():
        uid = uuid4().hex
        queue_name = f"test.m4.notifications.{uid}"
        retry_name = f"test.m4.retry.{uid}"
        dlq_name = f"test.m4.dlq.{uid}"
        recipient = uuid4()
        fact = f"test-{uid}"
        repo = NotificationRepository(database)
        conn = await aio_pika.connect_robust(broker)
        channel = await conn.channel()
        queue = await channel.declare_queue(queue_name, durable=True)
        dlq = await channel.declare_queue(f"{queue_name}.dlq", durable=True)
        retry = await channel.declare_exchange(retry_name, aio_pika.ExchangeType.DIRECT)
        dead = await channel.declare_exchange(dlq_name, aio_pika.ExchangeType.DIRECT)
        await dlq.bind(dead, queue_name)

        async def resolver(envelope):
            return NotificationInput(event_id=fact, recipient=recipient, channel="in-app", subject="test", body="test")

        consumer = NotificationConsumer(broker, queue_name, repo, resolver, retry_exchange=retry_name, dlq_exchange=dlq_name)
        try:
            await consumer.start()
            from test_consumer import event
            for body in (event(), event(), b"invalid"):
                await channel.default_exchange.publish(aio_pika.Message(body), routing_key=queue_name, mandatory=True)
            dead_lettered = False
            for _ in range(100):
                rows = await asyncio.to_thread(repo.list_for_recipient, recipient)
                if not dead_lettered:
                    incoming = await dlq.get(fail=False, timeout=1)
                    if incoming:
                        await incoming.ack()
                        dead_lettered = True
                if dead_lettered and rows:
                    break
                await asyncio.sleep(.1)
            else:
                pytest.fail("consumer did not persist the notification and route the invalid event to the test DLQ")
            assert len(rows) == 1
        finally:
            await consumer.close()
            await queue.delete(if_unused=False, if_empty=False)
            await dlq.delete(if_unused=False, if_empty=False)
            await retry.delete(if_unused=False)
            await dead.delete(if_unused=False)
            await conn.close()

    asyncio.run(run())
