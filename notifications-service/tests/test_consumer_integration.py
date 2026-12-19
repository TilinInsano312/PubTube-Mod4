"""Optional broker + database test. Use only disposable infrastructure."""
import asyncio
import os
import json
from datetime import datetime, timezone
from urllib.parse import urlparse
from uuid import uuid4

import aio_pika
import psycopg
import pytest

from notifications_app.consumer import NotificationConsumer
from notifications_app.delivery import DeliveryWorker
from notifications_app.migrate import migrate
from notifications_app.publication_notifications import resolve
from notifications_app.repository import NotificationRepository


def test_real_broker_to_postgres_and_external_delivery(monkeypatch):
    broker = os.getenv("M4_TEST_RABBIT_URL", "")
    database = os.getenv("M4_TEST_DATABASE_URL", "")
    if not broker or not database:
        pytest.skip("disposable RabbitMQ and PostgreSQL URLs are required")
    database_target = urlparse(database)
    if database_target.path != "/m4_isolated_test" or database_target.hostname not in {"localhost", "127.0.0.1", "pg", "postgres"}:
        pytest.fail("integration tests require the dedicated m4_isolated_test database")
    if urlparse(broker).hostname not in {"localhost", "127.0.0.1", "rabbit", "rabbitmq"}:
        pytest.fail("integration tests require an isolated RabbitMQ host")
    migrate(database)
    monkeypatch.setenv("NOTIFICATIONS_PUBLICATION_EVENTS", "publish.completed")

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

        consumer = NotificationConsumer(broker, queue_name, repo, resolve, prefetch=1, retry_exchange=retry_name, dlq_exchange=dlq_name)
        consumer.delivery_channels = ("email", "webhook")
        deliveries = []
        worker = DeliveryWorker(database, {
            "email": lambda item: deliveries.append(("email", item.recipient, item.subject)),
            "webhook": lambda item: deliveries.append(("webhook", item.recipient, item.subject)),
        })
        body = json.dumps({
            "id": fact,
            "type": "publish.completed",
            "version": 1,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "correlationId": str(uuid4()),
            "source": "module-3",
            "payload": {"ownerId": str(recipient)},
        }).encode()
        exchange = await channel.declare_exchange(f"test.m3.events.{uid}", aio_pika.ExchangeType.TOPIC)
        routing_key = "m3.publish.completed"
        await queue.bind(exchange, routing_key)
        try:
            await consumer.start()
            for message_body in (body, body, b"invalid"):
                await exchange.publish(aio_pika.Message(message_body), routing_key=routing_key, mandatory=True)
            for _ in range(100):
                rows = await asyncio.to_thread(repo.list_for_recipient, recipient)
                incoming = await dlq.get(fail=False, timeout=1)
                if incoming:
                    await incoming.ack()
                    rows = await asyncio.to_thread(repo.list_for_recipient, recipient)
                    break
                await asyncio.sleep(.1)
            else:
                pytest.fail("consumer did not route invalid event to test DLQ")
            assert len(rows) == 1
            assert await asyncio.to_thread(worker.deliver_next)
            assert await asyncio.to_thread(worker.deliver_next)
            assert not await asyncio.to_thread(worker.deliver_next)
            assert deliveries == [
                ("email", recipient, "Publicación completada"),
                ("webhook", recipient, "Publicación completada"),
            ]
        finally:
            await consumer.close()
            await queue.delete(if_unused=False, if_empty=False)
            await dlq.delete(if_unused=False, if_empty=False)
            await retry.delete(if_unused=False)
            await dead.delete(if_unused=False)
            await exchange.delete(if_unused=False)
            with psycopg.connect(database) as connection:
                connection.execute("DELETE FROM notifications WHERE event_id = %s", (fact,))
            await conn.close()

    asyncio.run(run())
