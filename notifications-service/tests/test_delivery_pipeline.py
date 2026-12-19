import asyncio
import json
from uuid import UUID, uuid4

import pytest

from notifications_app.delivery import DeliveryErrorClass, DeliveryResult, DeliveryStatus
from notifications_app.delivery_events import (
    InvalidNotificationCommand,
    UnsupportedNotificationCommand,
    normalize_notification_command,
)
from notifications_app.delivery_outbox import DeliveryIntent
from notifications_app.delivery_worker import DeliveryDispatcher, DeliveryIngestor
from notifications_app.recipients import AuthorizedDeliveryIdentity, AuthorizedRecipient
from notifications_app.retry import DeliveryRetryPolicy

NOTIFICATION_ID = UUID("5a2f9a72-59e2-5f38-8b0c-c13d434b8201")
OWNER_ID = UUID("702f3404-7187-43b9-98ae-4a4c65f109e0")
CORRELATION_ID = "93663a41-55ac-465d-b2ce-77eaa5a873c9"


def m2_command(owner_id: str | None = str(OWNER_ID)) -> dict[str, object]:
    return {
        "id": "f235ea7e-c987-4b31-a48a-a7637aeec96c",
        "type": "m2.notify.requested",
        "version": 1,
        "timestamp": "2026-12-18T10:00:00Z",
        "correlationId": CORRELATION_ID,
        "source": "module-2",
        "payload": {
            "notificationId": str(NOTIFICATION_ID),
            "reason": "publish.completed",
            "attempt": 1,
            "contentId": "content-1",
            "publication": {
                "contentId": "content-1",
                "youtubeVideoId": "youtube-1",
                "publishedAt": "2026-12-18T10:00:00Z",
                "ownerId": owner_id,
                "reason": "never persist this free-form field",
            },
        },
    }


def test_normalizer_uses_m2_semantic_id_and_only_safe_template_fields():
    normalized = normalize_notification_command(m2_command())

    assert normalized.notification_id == NOTIFICATION_ID
    assert normalized.recipient_id == OWNER_ID
    assert normalized.event_type == "publish.completed"
    assert normalized.correlation_id == CORRELATION_ID
    assert normalized.payload == {
        "contentId": "content-1",
        "youtubeVideoId": "youtube-1",
        "publishedAt": "2026-12-18T10:00:00Z",
    }


def test_normalizer_rejects_direct_m3_events_to_prevent_dual_ingress():
    event = m2_command()
    event["type"] = "publish.completed"

    with pytest.raises(UnsupportedNotificationCommand):
        normalize_notification_command(event)


@pytest.mark.parametrize("owner_id", [None, "service-client", "not-a-uuid"])
def test_normalizer_fails_closed_for_missing_or_non_user_owner(owner_id):
    with pytest.raises(InvalidNotificationCommand):
        normalize_notification_command(m2_command(owner_id))


def test_normalizer_rejects_unknown_m2_notification_semantics():
    event = m2_command()
    event["payload"]["reason"] = "publish.failed"

    with pytest.raises(UnsupportedNotificationCommand):
        normalize_notification_command(event)


class MemoryOutbox:
    def __init__(self):
        self.rows = {}
        self.calls = []
        self.claimed = []

    def enqueue_many(self, intents):
        inserted = 0
        for intent in intents:
            key = (intent.notification_id, intent.recipient_id, intent.channel)
            if key not in self.rows:
                self.rows[key] = intent
                inserted += 1
        self.calls.append(("enqueue", inserted))
        return inserted

    def claim_due(self, limit=20, lease_seconds=60):
        self.calls.append(("claim", limit, lease_seconds))
        claimed, self.claimed = self.claimed, []
        return claimed

    def mark_sent(self, delivery_id, provider_message_id=None):
        self.calls.append(("sent", delivery_id, provider_message_id))
        return True

    def schedule_retry(self, delivery_id, delay_seconds, error_code):
        self.calls.append(("retry", delivery_id, delay_seconds, error_code))
        return True

    def mark_failed(self, delivery_id, error_code):
        self.calls.append(("failed", delivery_id, error_code))
        return True


class Planner:
    async def channels_for(self, notification):
        return ["email", "webhook:slack", "email"]


class TrustedM2Policy:
    async def verify(self, envelope):
        return envelope.get("source") == "module-2"


class BrokerMessage:
    def __init__(self, body, order):
        self.body = body
        self.order = order

    async def ack(self):
        self.order.append("ack")


def test_ingestor_deduplicates_channels_and_persists_before_ack():
    async def run():
        order = []
        outbox = MemoryOutbox()
        original_enqueue = outbox.enqueue_many

        def enqueue(intents):
            count = original_enqueue(intents)
            order.append("persisted")
            return count

        outbox.enqueue_many = enqueue
        ingestor = DeliveryIngestor(outbox, Planner(), TrustedM2Policy())
        result = await ingestor.handle(BrokerMessage(json.dumps(m2_command()).encode(), order))

        assert result.planned == 2
        assert result.inserted == 2
        assert order == ["persisted", "ack"]
        assert {key[2] for key in outbox.rows} == {"email", "webhook:slack"}

        duplicate = await ingestor.ingest(m2_command())
        assert duplicate.planned == 2
        assert duplicate.inserted == 0

    asyncio.run(run())


def test_ingestor_does_not_ack_when_durable_enqueue_fails():
    async def run():
        class BrokenOutbox(MemoryOutbox):
            def enqueue_many(self, intents):
                raise ConnectionError("database unavailable")

        order = []
        ingestor = DeliveryIngestor(BrokenOutbox(), Planner(), TrustedM2Policy())
        message = BrokerMessage(json.dumps(m2_command()).encode(), order)

        with pytest.raises(ConnectionError):
            await ingestor.handle(message)
        assert order == []

    asyncio.run(run())


def test_ingestor_rejects_untrusted_source_before_planning_or_persistence():
    async def run():
        outbox = MemoryOutbox()
        ingestor = DeliveryIngestor(outbox, Planner(), TrustedM2Policy())
        event = m2_command()
        event["source"] = "untrusted-producer"

        with pytest.raises(PermissionError):
            await ingestor.ingest(event)
        assert outbox.calls == []

    asyncio.run(run())


class Provider:
    def __init__(self, result):
        self.result = result
        self.messages = []

    async def deliver(self, message):
        self.messages.append(message)
        return self.result


class TargetResolver:
    def __init__(self, result):
        self.result = result

    async def resolve(self, recipient_id, channel, *, correlation_id):
        return self.result


def claimed_intent(channel="email", attempt_count=1):
    return DeliveryIntent(
        id=uuid4(), notification_id=NOTIFICATION_ID, recipient_id=OWNER_ID,
        channel=channel, event_type="publish.completed",
        payload={"contentId": "content-1", "youtubeVideoId": "youtube-1", "publishedAt": "now"},
        correlation_id=CORRELATION_ID, attempt_count=attempt_count,
    )


def test_dispatcher_sends_with_stable_notification_id_and_records_success():
    async def run():
        outbox = MemoryOutbox()
        intent = claimed_intent()
        outbox.claimed = [intent]
        provider = Provider(DeliveryResult(status=DeliveryStatus.SENT, provider_message_id="smtp-1"))
        dispatcher = DeliveryDispatcher(
            outbox, TargetResolver(AuthorizedRecipient(OWNER_ID, "owner@example.test", "test-resolver")),
            {"email": provider},
        )

        summary = await dispatcher.dispatch_due()

        assert summary.claimed == summary.sent == 1
        assert provider.messages[0].event_id == str(NOTIFICATION_ID)
        assert outbox.calls[-1] == ("sent", intent.id, "smtp-1")

    asyncio.run(run())


def test_dispatcher_schedules_retry_after_using_shared_policy_cap():
    async def run():
        outbox = MemoryOutbox()
        intent = claimed_intent(channel="webhook:slack")
        outbox.claimed = [intent]
        provider = Provider(DeliveryResult(
            status=DeliveryStatus.FAILED,
            error_class=DeliveryErrorClass.TRANSIENT,
            error_code="RATE_LIMITED",
            retry_after_seconds=60,
        ))
        dispatcher = DeliveryDispatcher(
            outbox, TargetResolver(AuthorizedDeliveryIdentity(OWNER_ID, "test-channel-policy")),
            {"webhook:slack": provider},
            DeliveryRetryPolicy(max_delay_seconds=5),
        )

        summary = await dispatcher.dispatch_due()

        assert summary.retry_scheduled == 1
        assert outbox.calls[-1] == ("retry", intent.id, 5.0, "RATE_LIMITED")

    asyncio.run(run())


def test_dispatcher_fails_closed_when_channel_target_is_not_authorized():
    async def run():
        outbox = MemoryOutbox()
        intent = claimed_intent()
        outbox.claimed = [intent]
        provider = Provider(DeliveryResult(status=DeliveryStatus.SENT))
        dispatcher = DeliveryDispatcher(outbox, TargetResolver(None), {"email": provider})

        summary = await dispatcher.dispatch_due()

        assert summary.failed == 1
        assert provider.messages == []
        assert outbox.calls[-1] == ("failed", intent.id, "destination_not_authorized")

    asyncio.run(run())


def test_dispatcher_requires_email_specific_authorization_marker():
    async def run():
        outbox = MemoryOutbox()
        intent = claimed_intent()
        outbox.claimed = [intent]
        provider = Provider(DeliveryResult(status=DeliveryStatus.SENT))
        dispatcher = DeliveryDispatcher(
            outbox, TargetResolver(AuthorizedDeliveryIdentity(OWNER_ID, "identity-only")),
            {"email": provider},
        )

        summary = await dispatcher.dispatch_due()

        assert summary.failed == 1
        assert provider.messages == []

    asyncio.run(run())
