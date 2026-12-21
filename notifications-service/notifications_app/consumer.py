"""Optional subscriber; queue topology and trusted recipient resolver are external contracts.

No resolver is shipped: enabling this subscriber requires an explicitly configured
async callable that verifies ownership and returns a NotificationInput or None.
"""
import asyncio
import importlib
import inspect
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

import aio_pika
from pydantic import BaseModel, Field, ValidationError, field_validator

from .repository import NotificationInput, NotificationRepository

logger = logging.getLogger(__name__)

# Saga contract with M2 (PubTube-Modulo2 ADR-0005): every m2.notify.requested
# gets m4.team.notified or m4.notify.failed, without PII, on pubtube.events.
NOTIFY_REQUESTED = "m2.notify.requested"
TEAM_NOTIFIED = "m4.team.notified"
NOTIFY_FAILED = "m4.notify.failed"
EVENT_SOURCE = "module-4"


class EventEnvelope(BaseModel):
    id: str = Field(min_length=1)
    type: str = Field(min_length=1)
    version: int = Field(ge=1)
    timestamp: datetime
    correlationId: str = Field(min_length=1)
    causationId: str | None = None
    source: str = Field(min_length=1)
    payload: dict[str, Any]

    @field_validator("timestamp")
    @classmethod
    def timestamp_has_timezone(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("timestamp must include timezone")
        return value


class RecipientResolver(Protocol):
    """Adapter responsible for authorized ownership and semantic deduplication.

    Returning None rejects an unresolvable event. The adapter must use a trusted
    source; merely copying an untrusted owner field is not authorization.
    The notification's event_id is a stable *fact* identifier, shared by
    equivalent publication and notification-request events.
    """

    async def __call__(self, event: EventEnvelope) -> NotificationInput | None: ...


def load_resolver(path: str) -> RecipientResolver:
    if not path or ":" not in path:
        raise ValueError("NOTIFICATIONS_RECIPIENT_RESOLVER must name a trusted module:callable")
    module, name = path.split(":", 1)
    resolver = getattr(importlib.import_module(module), name)
    if not inspect.iscoroutinefunction(resolver):
        raise ValueError("notification recipient resolver must be an async callable")
    return resolver


def delivery_attempt(headers: dict[str, Any] | None) -> int:
    """Read our retry counter, not x-death for a different retry queue."""
    value = (headers or {}).get("x-m4-attempt", 1)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1000:
        # Invalid metadata is treated as exhausted, never as a new attempt.
        return 1000
    return value


class NotificationConsumer:
    """Consume an existing dedicated queue with manual acknowledgements."""

    def __init__(self, url: str, queue: str, repository: NotificationRepository,
                 resolver: RecipientResolver, prefetch: int = 10, max_attempts: int = 3,
                 retry_exchange: str = "pubtube.events.retry", dlq_exchange: str = "pubtube.events.dlq",
                 reconnect_seconds: float = 5, events_exchange: str = "pubtube.events"):
        self.url, self.queue, self.repository, self.resolver = url, queue, repository, resolver
        self.delivery_channels: tuple[str, ...] = ()
        self.prefetch, self.max_attempts = prefetch, max_attempts
        self.retry_exchange_name, self.dlq_exchange_name = retry_exchange, dlq_exchange
        self.reconnect_seconds = reconnect_seconds
        self.events_exchange_name = events_exchange
        self.events_exchange = None
        self.connection = None
        self.channel = None
        self.retry_exchange = None
        self.dlq_exchange = None

    async def start(self) -> None:
        # The robust connection retries both initial failures and later disconnects.
        self.connection = await aio_pika.connect_robust(self.url, fail_fast=False, reconnect_interval=self.reconnect_seconds)
        try:
            self.channel = await self.connection.channel(publisher_confirms=True, on_return_raises=True)
            await self.channel.set_qos(prefetch_count=self.prefetch)
            # Passive lookups avoid conflicting declarations on M2-owned topology.
            queue = await self.channel.get_queue(self.queue, ensure=True)
            self.retry_exchange = await self.channel.get_exchange(self.retry_exchange_name, ensure=True)
            self.dlq_exchange = await self.channel.get_exchange(self.dlq_exchange_name, ensure=True)
            # Not checked at start: M2 owns the exchange and replies are only
            # needed for m2.notify.requested.
            self.events_exchange = await self.channel.get_exchange(self.events_exchange_name, ensure=False)
            await queue.consume(self.handle, no_ack=False)
        except Exception:
            await self.connection.close()
            raise

    async def close(self) -> None:
        if self.connection:
            await self.connection.close()

    async def handle(self, message: aio_pika.IncomingMessage) -> None:
        try:
            event = EventEnvelope.model_validate_json(message.body)
        except (ValidationError, ValueError, json.JSONDecodeError):
            logger.warning("Invalid event envelope; routing to configured DLQ")
            await self._retry(message, permanent=True)
            return
        try:
            notification = await self.resolver(event)
            if notification is None:
                logger.warning("No authorized notification recipient; routing to DLQ", extra={"correlationId": event.correlationId})
                await self._reply_failed(event, "RECIPIENT_NOT_RESOLVED")
                await self._retry(message, permanent=True)
                return
            # A blocking connection must not block RabbitMQ heartbeats.
            if self.delivery_channels:
                await asyncio.to_thread(self.repository.store, notification, delivery_channels=self.delivery_channels)
            else:
                await asyncio.to_thread(self.repository.store, notification)
            # Duplicates also get a reply: the saga may have re-sent the request.
            await self._reply_notified(event, notification)
            await message.ack()
        except Exception as exc:
            logger.error("Notification processing failed", extra={"correlationId": event.correlationId, "error_type": type(exc).__name__})
            await self._retry(message)

    async def _publish_event(self, event_type: str, cause: EventEnvelope, payload: dict[str, Any]) -> None:
        if self.events_exchange is None:
            # Consumer not started against a broker (e.g. tests): nothing to answer to.
            logger.warning("Events exchange unavailable; saga reply skipped", extra={"correlationId": cause.correlationId})
            return
        envelope = {
            "id": str(uuid.uuid4()), "type": event_type, "version": 1,
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "correlationId": cause.correlationId, "causationId": cause.id,
            "source": EVENT_SOURCE, "payload": payload,
        }
        outgoing = aio_pika.Message(
            body=json.dumps(envelope).encode(), content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT, correlation_id=cause.correlationId,
            message_id=envelope["id"], type=event_type, app_id=EVENT_SOURCE,
        )
        confirmed = await self.events_exchange.publish(outgoing, routing_key=event_type, mandatory=True)
        if confirmed is False:
            raise RuntimeError("broker did not confirm saga reply")

    async def _reply_notified(self, event: EventEnvelope, notification: NotificationInput) -> None:
        if event.type != NOTIFY_REQUESTED:
            return
        await self._publish_event(TEAM_NOTIFIED, event, {
            "notificationId": event.payload.get("notificationId"),
            "channel": notification.channel,
            "recipientIds": [str(notification.recipient)],
            "status": "stored",
            "sentAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        })

    async def _reply_failed(self, event: EventEnvelope, reason: str) -> None:
        if event.type != NOTIFY_REQUESTED:
            return
        try:
            await self._publish_event(NOTIFY_FAILED, event, {
                "notificationId": event.payload.get("notificationId"),
                "reason": reason,
                "attempt": event.payload.get("attempt", 1),
                "retryable": False,
            })
        except Exception as exc:
            # The request still goes to the DLQ; the saga will time out instead.
            logger.error("Unable to publish m4.notify.failed", extra={"correlationId": event.correlationId, "error_type": type(exc).__name__})

    async def _retry(self, message: aio_pika.IncomingMessage, permanent: bool = False) -> None:
        try:
            attempt = delivery_attempt(message.headers)
            exhausted = permanent or attempt >= self.max_attempts
            exchange = self.dlq_exchange if exhausted else self.retry_exchange
            delay = None if exhausted else min(1000 * 2 ** (attempt - 1), 30000) / 1000
            outgoing = aio_pika.Message(
                body=message.body, headers={**(message.headers or {}), "x-m4-attempt": attempt + 1}, content_type=message.content_type,
                content_encoding=message.content_encoding, delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                correlation_id=message.correlation_id, message_id=message.message_id,
                type=message.type, app_id=message.app_id, expiration=delay,
            )
            confirmed = await exchange.publish(outgoing, routing_key=self.queue, mandatory=True)
            if confirmed is False:
                raise RuntimeError("broker did not confirm retry publication")
            await message.ack()
        except Exception as exc:
            # No ACK when the retry copy could not be confirmed by the broker.
            logger.error("Unable to route notification for retry", extra={"error_type": type(exc).__name__})
            await asyncio.sleep(1)
            await message.nack(requeue=True)


def consumer_from_environment() -> NotificationConsumer | None:
    """Disabled unless explicitly enabled with a trusted resolver and dedicated queue."""
    if os.getenv("NOTIFICATIONS_CONSUMER_ENABLED", "false").lower() != "true":
        return None
    url = os.getenv("RABBITMQ_URL", "")
    queue = os.getenv("NOTIFICATIONS_RABBITMQ_QUEUE", "")
    db_url = os.getenv("NOTIFICATIONS_DATABASE_URL", "")
    if not url or not queue or not db_url:
        raise ValueError("notification consumer requires broker, dedicated queue and database")
    if queue == "q.m4.experience":
        raise ValueError("notification consumer requires an independent queue")
    resolver = load_resolver(os.getenv("NOTIFICATIONS_RECIPIENT_RESOLVER", ""))
    prefetch = int(os.getenv("RABBITMQ_PREFETCH_COUNT", "10"))
    attempts = int(os.getenv("NOTIFICATIONS_MAX_ATTEMPTS", "3"))
    reconnect_seconds = float(os.getenv("RABBITMQ_RECONNECT_SECONDS", "5"))
    if prefetch < 1 or attempts < 1 or not 0 < reconnect_seconds < float("inf"):
        raise ValueError("prefetch, max attempts and reconnect seconds must be positive and finite")
    return NotificationConsumer(url, queue, NotificationRepository(db_url), resolver, prefetch, attempts,
                                os.getenv("NOTIFICATIONS_RETRY_EXCHANGE", "pubtube.events.retry"),
                                os.getenv("NOTIFICATIONS_DLQ_EXCHANGE", "pubtube.events.dlq"), reconnect_seconds,
                                os.getenv("RABBITMQ_EXCHANGE", "pubtube.events"))
