"""In-memory fan-out hub with bounded replay for SSE subscribers."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Mapping
from typing import Any

from .contracts import EventEnvelope
from .notifications import NotificationSubscriber


EventInput = EventEnvelope | Mapping[str, Any]


class EventSubscription:
    """One filtered, bounded queue attached to an :class:`EventHub`."""

    def __init__(self, *, correlation_id: str | None, max_queue_size: int) -> None:
        self.correlation_id = correlation_id
        self._queue: asyncio.Queue[EventEnvelope | None] = asyncio.Queue(
            maxsize=max_queue_size
        )
        self.closed = False
        self.close_reason: str | None = None

    def matches(self, event: EventEnvelope) -> bool:
        """Return whether this subscription accepts an event."""

        return self.correlation_id is None or event.correlation_id == self.correlation_id

    def push(self, event: EventEnvelope) -> None:
        """Queue an event or close a slow subscriber that cannot keep up."""

        if self.closed:
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self.close(reason="backpressure")

    async def get(self) -> EventEnvelope | None:
        """Wait for the next event, or ``None`` when the subscription closes."""

        return await self._queue.get()

    def close(self, *, reason: str = "closed") -> None:
        """Close the subscription and wake an awaiting stream generator."""

        if self.closed:
            return
        self.closed = True
        self.close_reason = reason
        try:
            self._queue.put_nowait(None)
        except asyncio.QueueFull:
            # Preserve the close sentinel even when a slow client filled the queue.
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                self._queue.put_nowait(None)
            except asyncio.QueueFull:
                pass

    def __aiter__(self) -> "EventSubscription":
        return self

    async def __anext__(self) -> EventEnvelope:
        event = await self.get()
        if event is None:
            raise StopAsyncIteration
        return event


class EventHub:
    """Validate, deduplicate and fan out events to timeline subscribers."""

    def __init__(
        self,
        *,
        replay_size: int = 256,
        queue_size: int = 128,
        notification_subscriber: NotificationSubscriber | None = None,
    ) -> None:
        if replay_size < 1:
            raise ValueError("replay_size must be positive")
        if queue_size < 1:
            raise ValueError("queue_size must be positive")
        self._replay_size = replay_size
        self._queue_size = queue_size
        self._notification_subscriber = notification_subscriber
        self._events: deque[EventEnvelope] = deque()
        self._event_ids: set[str] = set()
        self._subscriptions: set[EventSubscription] = set()
        self._lock = asyncio.Lock()
        self._closed = False

    async def publish(self, event: EventInput) -> bool:
        """Publish one event and return ``False`` for an already-seen ID."""

        envelope = (
            event
            if isinstance(event, EventEnvelope)
            else EventEnvelope.model_validate(event)
        )
        async with self._lock:
            if self._closed:
                raise RuntimeError("event hub is closed")
            if self._notification_subscriber is not None:
                self._notification_subscriber.accept(envelope)
            if envelope.id in self._event_ids:
                return False
            if len(self._events) >= self._replay_size:
                removed = self._events.popleft()
                self._event_ids.discard(removed.id)
            self._events.append(envelope)
            self._event_ids.add(envelope.id)
            for subscription in tuple(self._subscriptions):
                if subscription.matches(envelope):
                    subscription.push(envelope)
        return True

    async def subscribe(
        self,
        *,
        last_event_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventSubscription:
        """Register a subscriber and enqueue replay after ``Last-Event-ID``."""

        normalized_last_id = (last_event_id or "").strip() or None
        normalized_correlation = (correlation_id or "").strip() or None
        async with self._lock:
            if self._closed:
                raise RuntimeError("event hub is closed")
            subscription = EventSubscription(
                correlation_id=normalized_correlation,
                max_queue_size=self._queue_size,
            )
            replay = self._replay_after(normalized_last_id)
            self._subscriptions.add(subscription)
            for event in replay:
                if subscription.matches(event):
                    subscription.push(event)
            return subscription

    async def unsubscribe(self, subscription: EventSubscription) -> None:
        """Remove and close a subscriber without affecting other streams."""

        async with self._lock:
            self._subscriptions.discard(subscription)
            subscription.close()

    async def close(self) -> None:
        """Stop accepting events and wake all connected stream consumers."""

        async with self._lock:
            self._closed = True
            subscriptions = tuple(self._subscriptions)
            self._subscriptions.clear()
            for subscription in subscriptions:
                subscription.close(reason="hub_closed")

    @property
    def active_subscriptions(self) -> int:
        """Return the current number of registered stream consumers."""

        return len(self._subscriptions)

    @property
    def replayed_events(self) -> tuple[EventEnvelope, ...]:
        """Expose a read-only snapshot useful for diagnostics and tests."""

        return tuple(self._events)

    def _replay_after(self, last_event_id: str | None) -> tuple[EventEnvelope, ...]:
        if last_event_id is None:
            return ()
        events = tuple(self._events)
        for index, event in enumerate(events):
            if event.id == last_event_id:
                return events[index + 1 :]
        # If the ID fell out of the bounded replay window, replay what remains.
        return events
