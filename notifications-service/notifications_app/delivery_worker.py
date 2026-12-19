"""Durable handoff and provider dispatch for authorized notification routes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from .delivery import DeliveryErrorClass, DeliveryResult, DeliveryStatus, NotificationDelivery
from .delivery_events import NormalizedNotification, normalize_notification_command
from .delivery_outbox import DeliveryIntent, DeliveryOutbox, create_intents
from .recipients import AuthorizedDeliveryIdentity, AuthorizedRecipient
from .retry import DeliveryRetryPolicy
from .templates import InvalidNotificationPayload, UnsupportedNotificationEvent, render_event_notification


class DeliveryChannelPlanner(Protocol):
    """Return channels explicitly authorized by the user's preferences/source."""

    async def channels_for(self, notification: NormalizedNotification) -> Sequence[str]: ...


class NotificationCommandTrustPolicy(Protocol):
    """Verify producer provenance before event fields can influence a recipient."""

    async def verify(self, envelope: Mapping[str, object]) -> bool: ...


class AuthorizedDeliveryTargetResolver(Protocol):
    """Resolve one authorized identity at send time; email is channel-specific."""

    async def resolve(
        self,
        recipient_id: UUID,
        channel: str,
        *,
        correlation_id: str,
    ) -> AuthorizedRecipient | AuthorizedDeliveryIdentity | None: ...


@dataclass(frozen=True, slots=True)
class IngestResult:
    inserted: int
    planned: int


@dataclass(frozen=True, slots=True)
class DispatchSummary:
    claimed: int = 0
    sent: int = 0
    retry_scheduled: int = 0
    failed: int = 0


class DeliveryIngestor:
    """Persist planned channel intents before acknowledging a broker message.

    The caller remains responsible for routing raised permanent/transient errors
    through its broker retry/DLQ policy. A zero-channel plan is a valid explicit
    opt-out; a missing planner/resolver is never replaced by a global fallback.
    """

    def __init__(
        self,
        outbox: DeliveryOutbox,
        planner: DeliveryChannelPlanner,
        trust_policy: NotificationCommandTrustPolicy,
    ):
        self.outbox = outbox
        self.planner = planner
        self.trust_policy = trust_policy

    async def ingest(self, envelope: Mapping[str, object]) -> IngestResult:
        # The source string in an event is data, not proof of who published it.
        # A deployment must inject a policy bound to its trusted broker/topology
        # or signed-envelope contract; there is intentionally no permissive default.
        if not await self.trust_policy.verify(envelope):
            raise PermissionError("notification event provenance is not trusted")
        notification = normalize_notification_command(envelope)
        channels = list(await self.planner.channels_for(notification))
        intents = create_intents(notification, channels)
        inserted = await asyncio.to_thread(self.outbox.enqueue_many, intents)
        return IngestResult(inserted=inserted, planned=len(intents))

    async def handle(self, message: Any) -> IngestResult:
        """Validate and durably enqueue; ACK only after the transaction returns."""

        try:
            envelope = json.loads(message.body)
        except (TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("notification event is not valid JSON") from exc
        if not isinstance(envelope, Mapping):
            raise ValueError("notification event envelope must be an object")
        result = await self.ingest(envelope)
        await message.ack()
        return result


class DeliveryDispatcher:
    """Send claimed outbox rows with one attempt per provider invocation."""

    def __init__(
        self,
        outbox: DeliveryOutbox,
        target_resolver: AuthorizedDeliveryTargetResolver,
        providers: Mapping[str, NotificationDelivery],
        retry_policy: DeliveryRetryPolicy | None = None,
    ):
        self.outbox = outbox
        self.target_resolver = target_resolver
        self.providers = dict(providers)
        self.retry_policy = retry_policy or DeliveryRetryPolicy()

    async def dispatch_due(self, *, limit: int = 20, lease_seconds: float = 60) -> DispatchSummary:
        intents = await asyncio.to_thread(
            self.outbox.claim_due, limit=limit, lease_seconds=lease_seconds
        )
        sent = retries = failed = 0
        for intent in intents:
            outcome = await self._dispatch(intent)
            if outcome == "sent":
                sent += 1
            elif outcome == "retry":
                retries += 1
            else:
                failed += 1
        return DispatchSummary(len(intents), sent, retries, failed)

    async def _dispatch(self, intent: DeliveryIntent) -> str:
        provider = self.providers.get(intent.channel)
        if provider is None:
            await self._mark_failed(intent, "provider_not_configured")
            return "failed"

        try:
            recipient = await self.target_resolver.resolve(
                intent.recipient_id, intent.channel, correlation_id=intent.correlation_id
            )
        except Exception:
            # A resolver exception is an unavailable dependency, unlike an
            # explicit None (which means no authorized destination exists).
            return await self._record_result(
                intent,
                DeliveryResult(
                    status=DeliveryStatus.FAILED,
                    correlation_id=intent.correlation_id,
                    error_class=DeliveryErrorClass.TRANSIENT,
                    error_code="destination_resolution_unavailable",
                ),
            )

        if recipient is None or recipient.user_id != intent.recipient_id:
            await self._mark_failed(intent, "destination_not_authorized")
            return "failed"
        if intent.channel == "email" and not isinstance(recipient, AuthorizedRecipient):
            await self._mark_failed(intent, "email_destination_not_authorized")
            return "failed"
        if intent.channel != "email" and not isinstance(
            recipient, (AuthorizedRecipient, AuthorizedDeliveryIdentity)
        ):
            await self._mark_failed(intent, "destination_not_authorized")
            return "failed"

        try:
            message = render_event_notification(
                intent.event_type,
                intent.payload,
                recipient,
                event_id=str(intent.notification_id),
                correlation_id=intent.correlation_id,
            )
        except (InvalidNotificationPayload, UnsupportedNotificationEvent):
            await self._mark_failed(intent, "notification_template_invalid")
            return "failed"

        try:
            result = await provider.deliver(message)
        except Exception:
            # Provider adapters classify transport failures and should return a
            # DeliveryResult. An unclassified exception is terminal, not retried
            # indefinitely as if it were a known transient outage.
            await self._mark_failed(intent, "provider_unexpected_error")
            return "failed"

        return await self._record_result(intent, result)

    async def _record_result(self, intent: DeliveryIntent, result: DeliveryResult) -> str:
        if result.succeeded:
            updated = await asyncio.to_thread(
                self.outbox.mark_sent, intent.id, result.provider_message_id
            )
            if not updated:
                raise RuntimeError("delivery state changed before success could be recorded")
            return "sent"

        decision = self.retry_policy.decide(result, attempt=intent.attempt_count)
        if decision.should_retry and decision.delay_seconds is not None:
            updated = await asyncio.to_thread(
                self.outbox.schedule_retry,
                intent.id,
                decision.delay_seconds,
                result.error_code or decision.reason,
            )
            if not updated:
                raise RuntimeError("delivery state changed before retry could be recorded")
            return "retry"

        await self._mark_failed(intent, result.error_code or decision.reason)
        return "failed"

    async def _mark_failed(self, intent: DeliveryIntent, error_code: str) -> None:
        updated = await asyncio.to_thread(self.outbox.mark_failed, intent.id, error_code)
        if not updated:
            raise RuntimeError("delivery state changed before failure could be recorded")
