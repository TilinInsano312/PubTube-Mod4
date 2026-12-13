"""Real RabbitMQ-to-PostgreSQL test against disposable services only."""

import asyncio
import json
import os
from urllib.parse import urlparse
from uuid import uuid4

import aio_pika
import pytest

from app.events.access import ContractOwnerEventAccessPolicy
from app.events.contracts import EventEnvelope
from app.events.hub import EventHub
from app.events.source import RabbitMQEventSource
from app.events.timeline_store import PostgresTimelineStore


def test_real_rabbit_event_is_persisted_before_ack_and_private():
    broker_url = os.getenv("M4_TEST_RABBIT_URL", "")
    database_url = os.getenv("M4_TEST_DATABASE_URL", "")
    if not broker_url or not database_url:
        pytest.skip("disposable RabbitMQ and PostgreSQL URLs are required")
    if urlparse(broker_url).hostname not in {"localhost", "127.0.0.1", "rabbit", "rabbitmq"}:
        pytest.fail("RabbitMQ integration tests require an isolated test broker")
    if urlparse(database_url).hostname not in {"localhost", "127.0.0.1", "pg", "postgres"} or not urlparse(database_url).path.endswith("_test"):
        pytest.fail("timeline integration tests require an isolated *_test database")

    async def run():
        suffix = uuid4().hex
        exchange_name = f"m4.test.timeline.{suffix}"
        queue_name = f"m4.test.timeline.queue.{suffix}"
        routing_key = "m1.video.uploaded"
        owner = str(uuid4())
        repository = PostgresTimelineStore(database_url)
        repository.initialize()
        policy = ContractOwnerEventAccessPolicy({"module1-content"}, enabled=True)
        hub = EventHub(policy=policy, store=repository)
        source = RabbitMQEventSource(
            hub,
            url=broker_url,
            exchange_name=exchange_name,
            queue_name=queue_name,
            routing_keys=(routing_key,),
            prefetch_count=1,
            reconnect_seconds=1,
        )
        connection = None
        try:
            await source.start()
            for _ in range(100):
                if source._queue is not None and source._consumer_tag is not None:
                    break
                await asyncio.sleep(0.05)
            else:
                pytest.fail("Gateway consumer did not connect to disposable RabbitMQ")

            connection = await aio_pika.connect_robust(broker_url)
            channel = await connection.channel()
            exchange = await channel.declare_exchange(exchange_name, aio_pika.ExchangeType.TOPIC, durable=True)
            fact = {
                "id": f"test-{suffix}", "type": routing_key, "version": 1,
                "timestamp": "2026-12-13T00:00:00Z", "correlationId": f"corr-{suffix}",
                "source": "module1-content", "payload": {"contentId": f"content-{suffix}", "ownerId": owner},
            }
            body = json.dumps(fact).encode()
            await exchange.publish(aio_pika.Message(body=body, delivery_mode=aio_pika.DeliveryMode.PERSISTENT), routing_key)

            rows = []
            for _ in range(100):
                rows = await asyncio.to_thread(repository.replay, owner, None, correlation_id=None, limit=10)
                if rows:
                    break
                await asyncio.sleep(0.05)
            assert [row.id for row in rows] == [fact["id"]]

            # The duplicate is acknowledged but cannot create a second durable record.
            await exchange.publish(aio_pika.Message(body=body), routing_key)
            await asyncio.sleep(0.2)
            rows = await asyncio.to_thread(repository.replay, owner, None, correlation_id=None, limit=10)
            assert [row.id for row in rows] == [fact["id"]]

            # Missing owner is accepted from the queue but is neither persisted nor fanned out.
            private_unknown = {**fact, "id": f"unowned-{suffix}", "payload": {"contentId": f"content-{suffix}"}}
            await exchange.publish(aio_pika.Message(body=json.dumps(private_unknown).encode()), routing_key)
            await asyncio.sleep(0.2)
            rows = await asyncio.to_thread(repository.replay, owner, None, correlation_id=None, limit=10)
            assert [row.id for row in rows] == [fact["id"]]
        finally:
            await source.stop()
            if connection is not None:
                channel = await connection.channel()
                queue = await channel.declare_queue(queue_name, durable=True)
                exchange = await channel.declare_exchange(exchange_name, aio_pika.ExchangeType.TOPIC, durable=True)
                await queue.delete(if_unused=False, if_empty=False)
                await exchange.delete(if_unused=False)
                await connection.close()

    asyncio.run(run())
