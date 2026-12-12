"""Contract tests; these do not establish a contract with other modules."""
import asyncio
import json
from uuid import uuid4

import pytest

from notifications_app.consumer import NotificationConsumer, consumer_from_environment, delivery_attempt
from notifications_app.repository import NotificationInput


class Message:
    def __init__(self, body):
        self.body = body
        self.actions = []
        self.headers = {}
        self.content_type = "application/json"
        self.content_encoding = None
        self.correlation_id = "test-correlation"
        self.message_id = "test-message"
        self.type = None
        self.app_id = None

    async def ack(self):
        self.actions.append("ack")

    async def reject(self, requeue):
        self.actions.append(("reject", requeue))

    async def nack(self, requeue):
        self.actions.append(("nack", requeue))


class Repository:
    def __init__(self):
        self.saved = []

    def store(self, item):
        self.saved.append(item)
        return True


def event():
    return json.dumps({"id": "test-event", "type": "publish.completed", "version": 1,
                       "timestamp": "2026-12-12T10:00:00Z", "correlationId": "test-correlation",
                       "source": "module-3", "payload": {"contentId": "test-content"}}).encode()


def test_disabled_and_missing_resolver_fail_closed(monkeypatch):
    monkeypatch.delenv("NOTIFICATIONS_CONSUMER_ENABLED", raising=False)
    assert consumer_from_environment() is None
    monkeypatch.setenv("NOTIFICATIONS_CONSUMER_ENABLED", "true")
    monkeypatch.setenv("RABBITMQ_URL", "amqp://localhost")
    monkeypatch.setenv("NOTIFICATIONS_DATABASE_URL", "postgresql://localhost/test")
    monkeypatch.setenv("NOTIFICATIONS_RABBITMQ_QUEUE", "q.m4.notifications")
    monkeypatch.delenv("NOTIFICATIONS_RECIPIENT_RESOLVER", raising=False)
    with pytest.raises(ValueError):
        consumer_from_environment()


def test_reconnect_interval_configuration(monkeypatch):
    async def resolver(event):
        return None

    monkeypatch.setenv("NOTIFICATIONS_CONSUMER_ENABLED", "true")
    monkeypatch.setenv("RABBITMQ_URL", "amqp://localhost")
    monkeypatch.setenv("NOTIFICATIONS_DATABASE_URL", "postgresql://localhost/test")
    monkeypatch.setenv("NOTIFICATIONS_RABBITMQ_QUEUE", "q.m4.notifications")
    monkeypatch.setattr("notifications_app.consumer.load_resolver", lambda path: resolver)
    monkeypatch.setenv("RABBITMQ_RECONNECT_SECONDS", "2.5")
    assert consumer_from_environment().reconnect_seconds == 2.5
    for invalid in ("0", "-1", "nan", "inf"):
        monkeypatch.setenv("RABBITMQ_RECONNECT_SECONDS", invalid)
        with pytest.raises(ValueError):
            consumer_from_environment()


def test_persist_before_ack_and_unresolvable_event_rejected():
    async def run():
        repo = Repository()
        recipient = uuid4()

        async def resolve(envelope):
            assert envelope.type == "publish.completed"
            return NotificationInput(event_id="stable-fact", recipient=recipient, channel="in-app", subject="ok", body="ok")

        consumer = NotificationConsumer("unused", "q.test", repo, resolve)
        class DLQ:
            calls = 0

            async def publish(self, message, routing_key, mandatory):
                assert routing_key == "q.test"
                assert mandatory is True
                self.calls += 1

        consumer.dlq_exchange = DLQ()
        message = Message(event())
        await consumer.handle(message)
        assert len(repo.saved) == 1
        assert message.actions == ["ack"]

        async def unresolved(envelope):
            return None

        consumer.resolver = unresolved
        message = Message(event())
        await consumer.handle(message)
        assert message.actions == ["ack"]
        assert len(repo.saved) == 1

        message = Message(b"not a valid envelope")
        await consumer.handle(message)
        assert message.actions == ["ack"]
        assert consumer.dlq_exchange.calls == 2

    asyncio.run(run())


def test_transient_failure_routes_to_retry_before_ack():
    async def run():
        class BrokenRepository:
            def store(self, item):
                raise ConnectionError("test failure")

        class Exchange:
            async def publish(self, message, routing_key, mandatory):
                assert routing_key == "q.test"
                assert mandatory is True
                assert message.headers["x-m4-attempt"] == 2
                actions.append("publish")

        async def resolve(envelope):
            return NotificationInput(event_id="stable-fact", recipient=uuid4(), channel="in-app", subject="ok", body="ok")

        consumer = NotificationConsumer("unused", "q.test", BrokenRepository(), resolve)
        consumer.retry_exchange = Exchange()
        message = Message(event())
        actions = message.actions
        await consumer.handle(message)
        assert actions == ["publish", "ack"]
        assert delivery_attempt({"x-m4-attempt": 3}) == 3
        assert delivery_attempt({"x-m4-attempt": "invalid"}) == 1000
        assert delivery_attempt({"x-death": [{"queue": "q.test.retry", "count": 2}]}) == 1

    asyncio.run(run())


def test_unconfirmed_retry_never_acknowledges_original(monkeypatch):
    async def run():
        class Exchange:
            async def publish(self, message, routing_key, mandatory):
                return False

        async def no_wait(seconds):
            return None

        async def resolve(envelope):
            return None

        monkeypatch.setattr("notifications_app.consumer.asyncio.sleep", no_wait)
        consumer = NotificationConsumer("unused", "q.test", Repository(), resolve)
        consumer.dlq_exchange = Exchange()
        message = Message(b"invalid")
        await consumer.handle(message)
        assert message.actions == [("nack", True)]

    asyncio.run(run())
