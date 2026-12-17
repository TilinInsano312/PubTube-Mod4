"""Event source adapters for the Module 4 event hub."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, Protocol

from pydantic import ValidationError

from ..observability.logging import get_logger, reset_log_context, set_log_context
from .contracts import EventEnvelope
from .hub import EventHub


class EventSource(Protocol):
    """Lifecycle contract implemented by mock and broker-backed sources."""

    name: str

    async def start(self) -> None:
        """Start consuming or producing events."""

    async def stop(self) -> None:
        """Stop consuming or producing events."""


class MockEventSource:
    """Deterministic local source used before the M2 broker is available."""

    name = "mock"

    def __init__(
        self,
        hub: EventHub,
        *,
        interval_seconds: float = 0.0,
        logger: logging.Logger | None = None,
    ) -> None:
        self._hub = hub
        self._interval_seconds = interval_seconds
        self._logger = logger or get_logger()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._sequence = 0

    async def start(self) -> None:
        """Start optional periodic mock events when an interval is configured."""

        self._stop_event.clear()
        if self._interval_seconds > 0:
            self._task = asyncio.create_task(
                self._run(),
                name="pubtube-mock-event-source",
            )

    async def stop(self) -> None:
        """Cancel the periodic mock producer."""

        self._stop_event.set()
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        finally:
            self._task = None

    async def emit(self, event: EventEnvelope | dict[str, Any]) -> bool:
        """Publish a supplied envelope for deterministic tests and local demos."""

        return await self._hub.publish(event)

    async def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._interval_seconds,
                )
            except asyncio.TimeoutError:
                self._sequence += 1
                correlation_id = f"mock-correlation-{self._sequence}"
                event = EventEnvelope(
                    id=f"mock-event-{self._sequence}",
                    type="video.uploaded" if self._sequence % 2 else "metadata.updated",
                    version=1,
                    timestamp=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                    correlationId=correlation_id,
                    source="module4.mock",
                    payload={
                        "sequence": self._sequence,
                        "message": "Mock event for the Module 4 timeline",
                    },
                )
                await self._hub.publish(event)
            except asyncio.CancelledError:
                raise
            except Exception:
                self._logger.error(
                    "mock event source failed",
                    extra={
                        "errorCode": "EVENT_SOURCE_ERROR",
                        "errorReason": "publish_failed",
                        "transport": "mock",
                    },
                )


class RabbitMQEventSource:
    """Robust RabbitMQ topic consumer for the agreed M2 event exchange.

    ``aio-pika`` is imported lazily so the Gateway can run with the default
    mock source even in development environments that do not have a broker.
    """

    name = "rabbitmq"

    def __init__(
        self,
        hub: EventHub,
        *,
        url: str,
        exchange_name: str,
        queue_name: str,
        routing_keys: Sequence[str],
        prefetch_count: int,
        reconnect_seconds: float,
        provisioned: bool = False,
        logger: logging.Logger | None = None,
    ) -> None:
        if not url.strip():
            raise ValueError("RABBITMQ_URL is required when EVENTS_SOURCE=rabbitmq")
        self._hub = hub
        self._url = url
        self._exchange_name = exchange_name
        self._queue_name = queue_name
        self._routing_keys = tuple(routing_keys)
        self._prefetch_count = prefetch_count
        self._reconnect_seconds = reconnect_seconds
        self._provisioned = provisioned
        self._logger = logger or get_logger()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._connection: Any = None
        self._channel: Any = None
        self._queue: Any = None
        self._consumer_tag: str | None = None

    async def start(self) -> None:
        """Start a reconnecting consumer task."""

        self._stop_event.clear()
        self._task = asyncio.create_task(
            self._run(),
            name="pubtube-rabbitmq-event-source",
        )

    async def stop(self) -> None:
        """Stop the consumer and close broker resources."""

        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None
        await self._close_resources()

    async def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self._consume_until_stopped()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._logger.error(
                    "rabbitmq event source unavailable; retrying",
                    extra={
                        "errorCode": "EVENT_SOURCE_UNAVAILABLE",
                        "errorReason": type(exc).__name__,
                        "transport": "rabbitmq",
                    },
                )
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(),
                        timeout=self._reconnect_seconds,
                    )
                except asyncio.TimeoutError:
                    pass

    async def _consume_until_stopped(self) -> None:
        try:
            import aio_pika

            connection = await aio_pika.connect_robust(self._url)
            self._connection = connection
            channel = await connection.channel()
            self._channel = channel
            await channel.set_qos(prefetch_count=self._prefetch_count)
            if self._provisioned:
                queue = await channel.get_queue(self._queue_name, ensure=True)
            else:
                exchange = await channel.declare_exchange(
                    self._exchange_name, aio_pika.ExchangeType.TOPIC, durable=True,
                )
                queue = await channel.declare_queue(
                    self._queue_name, durable=True, auto_delete=False,
                )
                for routing_key in self._routing_keys:
                    await queue.bind(exchange, routing_key=routing_key)
            self._queue = queue
            self._consumer_tag = await queue.consume(self._on_message, no_ack=False)
            self._logger.info(
                "rabbitmq event source connected",
                extra={
                    "eventType": "event.source.connected",
                    "transport": "rabbitmq",
                },
            )
            await self._stop_event.wait()
        finally:
            await self._close_resources()

    async def _close_resources(self) -> None:
        queue, channel, connection = self._queue, self._channel, self._connection
        consumer_tag = self._consumer_tag
        self._queue = None
        self._channel = None
        self._connection = None
        self._consumer_tag = None
        if queue is not None and consumer_tag is not None:
            try:
                await queue.cancel(consumer_tag)
            except (Exception, asyncio.CancelledError):
                pass
        if channel is not None:
            try:
                await channel.close()
            except (Exception, asyncio.CancelledError):
                pass
        if connection is not None:
            try:
                await connection.close()
            except (Exception, asyncio.CancelledError):
                pass

    async def _on_message(self, message: Any) -> None:
        raw: object = None
        event_id: str | None = None
        try:
            raw = json.loads(message.body.decode("utf-8"))
            if isinstance(raw, dict):
                candidate = raw.get("id")
                event_id = candidate if isinstance(candidate, str) else None
            envelope = EventEnvelope.model_validate(raw)
        except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, TypeError) as exc:
            self._logger.warning(
                "rejected invalid event envelope from rabbitmq",
                extra={
                    "eventId": event_id,
                    "errorCode": "EVENT_INVALID",
                    "errorReason": type(exc).__name__,
                    "transport": "rabbitmq",
                },
            )
            await message.reject(requeue=False)
            return

        context_tokens = set_log_context(
            envelope.correlation_id,
            envelope.causation_id,
        )
        try:
            resolve_owner = getattr(self._hub.policy, "owner_id", lambda _event: None)
            owner_unverified = (
                self._hub.store is not None
                and self._hub.policy.available
                and resolve_owner(envelope) is None
            )
            accepted = await self._hub.publish(envelope)
            await message.ack()
            self._logger.log(
                logging.WARNING if owner_unverified else logging.INFO,
                "rabbitmq event ignored because owner is unverified" if owner_unverified else "event processed from rabbitmq",
                extra={
                    "eventId": envelope.id,
                    "eventType": envelope.type,
                    "eventDisposition": "owner_unverified" if owner_unverified else ("accepted" if accepted else "duplicate"),
                    "transport": "rabbitmq",
                },
            )
        except Exception as exc:
            self._logger.error(
                "event delivery failed; rabbitmq message will be retried",
                extra={
                    "eventId": envelope.id,
                    "eventType": envelope.type,
                    "errorCode": "EVENT_DELIVERY_ERROR",
                    "errorReason": type(exc).__name__,
                    "transport": "rabbitmq",
                },
            )
            await message.reject(requeue=True)
        finally:
            reset_log_context(context_tokens)
