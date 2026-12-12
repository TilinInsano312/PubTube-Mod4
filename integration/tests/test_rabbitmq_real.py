"""Gateway consumer against a disposable RabbitMQ, never a DEV broker."""
import asyncio
import json
import os
from uuid import uuid4

import pytest

from app.events.hub import EventHub
from app.events.source import RabbitMQEventSource


@pytest.mark.skipif(not os.getenv("M4_TEST_RABBIT_URL"), reason="isolated RabbitMQ not configured")
def test_gateway_receives_envelope_and_deduplicates():
    import aio_pika

    class FixturePolicy:
        available = True

        def allows(self, user_id, event):
            return event.payload.get("owner") == user_id

    async def run():
        url = os.environ["M4_TEST_RABBIT_URL"]
        name = "m4-test-" + uuid4().hex
        hub = EventHub(policy=FixturePolicy())
        subscription = await hub.subscribe(user_id="test-a")
        source = RabbitMQEventSource(hub, url=url, exchange_name=name, queue_name=name,
                                    routing_keys=["m3.publish.completed"], prefetch_count=1,
                                    reconnect_seconds=0.2)
        await source.start()
        connection = None
        try:
            for _ in range(100):
                if source._consumer_tag:
                    break
                await asyncio.sleep(0.1)
            assert source._consumer_tag
            connection = await aio_pika.connect_robust(url)
            channel = await connection.channel()
            exchange = await channel.get_exchange(name)
            body = json.dumps({"id": "test-event", "type": "publish.completed", "version": 1,
                               "timestamp": "2026-12-12T00:00:00Z", "correlationId": "test-correlation",
                               "source": "fixture", "payload": {"owner": "test-a"}}).encode()
            await exchange.publish(aio_pika.Message(body), routing_key="m3.publish.completed")
            event = await asyncio.wait_for(subscription.get(), 5)
            assert event.id == "test-event" and event.correlation_id == "test-correlation"
            await exchange.publish(aio_pika.Message(body), routing_key="m3.publish.completed")
            await asyncio.sleep(0.5)
            assert len(hub.replayed_events) == 1
        finally:
            await source.stop()
            await hub.close()
            if connection:
                await connection.close()

    asyncio.run(run())
