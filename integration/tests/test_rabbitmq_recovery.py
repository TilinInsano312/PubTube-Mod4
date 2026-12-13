"""RabbitMQ recovery with an explicitly isolated broker; orchestrator restarts it.

The owner contract here is a fixture, not an assertion about M3's envelopes.
Run only through scripts/integration/test_rabbitmq_recovery.sh.
"""
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from app.events.hub import EventHub
from app.events.source import RabbitMQEventSource


@pytest.mark.skipif(not os.getenv("M4_RECOVERY_MARKERS"), reason="isolated restart harness not configured")
def test_reconnect_and_durable_pending_message():
    import aio_pika

    marker_dir = Path(os.environ["M4_RECOVERY_MARKERS"])
    url = os.environ["M4_TEST_RABBIT_URL"]
    name = "m4-recovery-" + uuid4().hex

    class FixturePolicy:
        available = True

        def allows(self, user_id, event):
            return event.payload.get("owner") == user_id

    async def marker(name, wait_for):
        (marker_dir / name).touch()
        for _ in range(600):
            if (marker_dir / wait_for).exists():
                return
            await asyncio.sleep(0.1)
        pytest.fail(f"recovery harness did not signal {wait_for}")

    def message(event_id):
        body = json.dumps({"id": event_id, "type": "publish.completed", "version": 1,
                           "timestamp": "2026-12-12T00:00:00Z", "correlationId": "test-recovery",
                           "source": "fixture", "payload": {"owner": "test-a"}}).encode()
        return aio_pika.Message(body, delivery_mode=aio_pika.DeliveryMode.PERSISTENT)

    async def send(event_id):
        connection = await asyncio.wait_for(
            aio_pika.connect_robust(url, fail_fast=False, reconnect_interval=1), timeout=45
        )
        try:
            channel = await connection.channel(publisher_confirms=True)
            exchange = await channel.get_exchange(name)
            await exchange.publish(message(event_id), routing_key="m3.publish.completed", mandatory=True)
        finally:
            await connection.close()

    async def wait_connected(source):
        for _ in range(300):
            if source._consumer_tag:
                return
            await asyncio.sleep(.1)
        pytest.fail("gateway consumer did not connect")

    async def run():
        hub = EventHub(policy=FixturePolicy())
        subscription = await hub.subscribe(user_id="test-a")
        source = RabbitMQEventSource(hub, url=url, exchange_name=name, queue_name=name,
                                     routing_keys=["m3.publish.completed"], prefetch_count=1,
                                     reconnect_seconds=0.2)
        await source.start()
        try:
            await wait_connected(source)
            await send("before-restart")
            assert (await asyncio.wait_for(subscription.get(), 10)).id == "before-restart"
            await marker("restart_1", "resumed_1")
            await send("after-restart")
            assert (await asyncio.wait_for(subscription.get(), 30)).id == "after-restart"
            # No active consumer while a persistent message is accepted.
            await source.stop()
            await send("pending-restart")
            await marker("restart_2", "resumed_2")
            await source.start()
            await wait_connected(source)
            assert (await asyncio.wait_for(subscription.get(), 30)).id == "pending-restart"
        finally:
            await source.stop()
            await hub.close()

    asyncio.run(run())
