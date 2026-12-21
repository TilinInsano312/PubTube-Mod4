"""Owner-based resolver and M2 saga replies (ADR-0005 of PubTube-Modulo2)."""
import asyncio
import json
from uuid import NAMESPACE_URL, uuid4, uuid5

from notifications_app.consumer import EventEnvelope, NotificationConsumer
from notifications_app.owner_resolver import resolve

OWNER = str(uuid4())
CORRELATION = str(uuid4())
CONTENT = str(uuid4())
COMPLETED = {"contentId": CONTENT, "youtubeVideoId": "yt-123", "publishedAt": "2026-12-20T10:00:00Z", "ownerId": OWNER}


def envelope(event_type, source, payload):
    return {"id": str(uuid4()), "type": event_type, "version": 1, "timestamp": "2026-12-20T10:00:00Z",
            "correlationId": CORRELATION, "causationId": None, "source": source, "payload": payload}


def notify_requested(publication=COMPLETED):
    notification_id = str(uuid5(NAMESPACE_URL, f"{CORRELATION}:{CONTENT}:publish.completed"))
    return envelope("m2.notify.requested", "module-2", {
        "notificationId": notification_id, "reason": "publish.completed", "attempt": 1,
        "contentId": CONTENT, "publication": publication,
    })


def run(coro):
    return asyncio.run(coro)


def test_m3_completed_and_m2_request_share_the_same_fact():
    direct = run(resolve(EventEnvelope.model_validate(envelope("publish.completed", "module-3", COMPLETED))))
    requested = run(resolve(EventEnvelope.model_validate(notify_requested())))
    assert direct is not None and requested is not None
    assert str(direct.recipient) == OWNER
    assert direct.event_id == requested.event_id
    assert direct.subject == "Publicación completada"
    assert "yt-123" in direct.body


def test_routing_key_style_type_is_accepted():
    item = run(resolve(EventEnvelope.model_validate(envelope("m3.publish.completed", "module-3", COMPLETED))))
    assert item is not None


def test_untrusted_source_and_non_user_owner_are_rejected():
    assert run(resolve(EventEnvelope.model_validate(envelope("publish.completed", "module-1", COMPLETED)))) is None
    service_owned = {**COMPLETED, "ownerId": "m4-dashboard-client"}
    assert run(resolve(EventEnvelope.model_validate(envelope("publish.completed", "module-3", service_owned)))) is None
    missing = {key: value for key, value in COMPLETED.items() if key != "ownerId"}
    assert run(resolve(EventEnvelope.model_validate(envelope("publish.completed", "module-3", missing)))) is None


def test_failed_attempts_are_distinct_facts():
    base = {"contentId": CONTENT, "errorCode": "PUBLISH_FAILED", "ownerId": OWNER}
    first = run(resolve(EventEnvelope.model_validate(envelope("publish.failed", "module-3", {**base, "attempt": 1}))))
    second = run(resolve(EventEnvelope.model_validate(envelope("publish.failed", "module-3", {**base, "attempt": 2}))))
    assert first.event_id != second.event_id


class Message:
    def __init__(self, body):
        self.body, self.actions, self.headers = body, [], {}
        self.content_type, self.content_encoding = "application/json", None
        self.correlation_id, self.message_id, self.type, self.app_id = CORRELATION, "m", None, None

    async def ack(self):
        self.actions.append("ack")

    async def nack(self, requeue):
        self.actions.append(("nack", requeue))


class Exchange:
    def __init__(self):
        self.published = []

    async def publish(self, message, routing_key, mandatory):
        self.published.append((routing_key, json.loads(message.body)))


class Repository:
    def __init__(self):
        self.saved = []

    def store(self, item):
        self.saved.append(item)
        return True


def test_notify_request_is_stored_and_answered_to_the_saga():
    consumer = NotificationConsumer("unused", "q.m4.notifications", Repository(), resolve)
    consumer.events_exchange = Exchange()
    request = notify_requested()
    message = Message(json.dumps(request).encode())
    run(consumer.handle(message))
    assert message.actions == ["ack"]
    assert len(consumer.repository.saved) == 1
    routing_key, reply = consumer.events_exchange.published[0]
    assert routing_key == reply["type"] == "m4.team.notified"
    assert reply["source"] == "module-4"
    assert reply["correlationId"] == CORRELATION and reply["causationId"] == request["id"]
    assert reply["payload"]["notificationId"] == request["payload"]["notificationId"]
    assert reply["payload"]["recipientIds"] == [OWNER]
    assert "subject" not in reply["payload"] and "body" not in reply["payload"]


def test_unresolvable_request_reports_failure_and_goes_to_dlq():
    consumer = NotificationConsumer("unused", "q.m4.notifications", Repository(), resolve)
    consumer.events_exchange = Exchange()
    consumer.dlq_exchange = Exchange()
    message = Message(json.dumps(notify_requested({**COMPLETED, "ownerId": None})).encode())
    run(consumer.handle(message))
    assert message.actions == ["ack"]
    assert consumer.repository.saved == []
    routing_key, reply = consumer.events_exchange.published[0]
    assert routing_key == "m4.notify.failed"
    assert reply["payload"]["retryable"] is False
    assert consumer.dlq_exchange.published[0][0] == "q.m4.notifications"


def test_publication_events_do_not_reply_to_the_saga():
    consumer = NotificationConsumer("unused", "q.m4.notifications", Repository(), resolve)
    consumer.events_exchange = Exchange()
    message = Message(json.dumps(envelope("publish.completed", "module-3", COMPLETED)).encode())
    run(consumer.handle(message))
    assert message.actions == ["ack"]
    assert consumer.events_exchange.published == []


def test_request_without_broker_exchange_is_stored_without_reply():
    consumer = NotificationConsumer("unused", "q.m4.notifications", Repository(), resolve)
    message = Message(json.dumps(notify_requested()).encode())
    run(consumer.handle(message))
    assert message.actions == ["ack"]
    assert len(consumer.repository.saved) == 1
