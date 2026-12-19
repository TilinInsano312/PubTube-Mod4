"""Opt-in T3 dispatcher smoke test against the local Mailpit sink only."""

import asyncio
import os
from uuid import UUID, uuid4

import pytest

from notifications_app.delivery import DeliveryStatus
from notifications_app.delivery_outbox import DeliveryIntent
from notifications_app.delivery_worker import DeliveryDispatcher
from notifications_app.recipients import AuthorizedRecipient
from notifications_app.smtp import SMTPConfig, SMTPProvider


class MailpitOutbox:
    def __init__(self, intent: DeliveryIntent):
        self.intent = intent
        self.saved_status = None
        self.provider_message_id = None

    def claim_due(self, limit=20, lease_seconds=60):
        return [self.intent]

    def mark_sent(self, delivery_id, provider_message_id=None):
        if delivery_id != self.intent.id:
            return False
        self.saved_status = "sent"
        self.provider_message_id = provider_message_id
        return True

    def schedule_retry(self, delivery_id, delay_seconds, error_code):
        return False

    def mark_failed(self, delivery_id, error_code):
        if delivery_id != self.intent.id:
            return False
        self.saved_status = "failed"
        return True


class MailpitRecipientResolver:
    def __init__(self, owner_id: UUID, email: str):
        self.owner_id = owner_id
        self.email = email

    async def resolve(self, recipient_id, channel, *, correlation_id):
        if channel != "email" or recipient_id != self.owner_id:
            return None
        return AuthorizedRecipient(
            user_id=self.owner_id,
            email=self.email,
            source="mailpit-test-fixture",
        )


def test_delivery_dispatcher_accepts_synthetic_email_into_local_mailpit():
    if os.getenv("M4_MAILPIT_TEST_ENABLED", "false").lower() != "true":
        pytest.skip("set M4_MAILPIT_TEST_ENABLED=true to send a synthetic message to Mailpit")

    host = os.getenv("M4_MAILPIT_SMTP_HOST", "127.0.0.1").lower()
    port = int(os.getenv("M4_MAILPIT_SMTP_PORT", "1025"))
    if host not in {"127.0.0.1", "localhost", "::1", "mailpit"} or port != 1025:
        pytest.fail("Mailpit smoke test only permits local Mailpit on SMTP port 1025")

    async def run():
        owner_id = uuid4()
        notification_id = uuid4()
        email = f"t3-{notification_id.hex}@localhost.test"
        intent = DeliveryIntent(
            id=uuid4(),
            notification_id=notification_id,
            recipient_id=owner_id,
            channel="email",
            event_type="publish.completed",
            payload={
                "contentId": "mailpit-smoke-test",
                "youtubeVideoId": "synthetic-video",
                "publishedAt": "2026-12-18T12:00:00Z",
            },
            correlation_id=str(uuid4()),
            attempt_count=1,
        )
        outbox = MailpitOutbox(intent)
        smtp = SMTPProvider(
            SMTPConfig(
                enabled=True,
                host=host,
                port=port,
                from_email="no-reply@localhost.test",
                from_name="PubTube local T3 test",
                use_tls=False,
                use_ssl=False,
                timeout_seconds=3,
            )
        )
        dispatcher = DeliveryDispatcher(
            outbox,
            MailpitRecipientResolver(owner_id, email),
            {"email": smtp},
        )

        summary = await dispatcher.dispatch_due(limit=1)

        assert summary.claimed == summary.sent == 1
        assert outbox.saved_status == "sent"
        assert outbox.provider_message_id
        assert smtp.enabled
        assert DeliveryStatus.SENT.value == outbox.saved_status

    asyncio.run(run())
