"""Owner-scoped event fan-out with bounded memory and optional durable replay."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Mapping
from typing import Any

from .access import EventAccessPolicy, UnavailableEventAccessPolicy
from .contracts import EventEnvelope
from .timeline_store import TimelineStore


EventInput = EventEnvelope | Mapping[str, Any]


class EventSubscription:
    """One filtered, bounded queue attached to an :class:`EventHub`."""

    def __init__(self, *, user_id: str, policy: EventAccessPolicy, correlation_id: str | None, max_queue_size: int) -> None:
        self.user_id = user_id
        self.policy = policy
        self.correlation_id = correlation_id
        self._queue: asyncio.Queue[EventEnvelope | None] = asyncio.Queue(
            maxsize=max_queue_size
        )
        self.closed = False
        self.close_reason: str | None = None

    def matches(self, event: EventEnvelope) -> bool:
        """Return whether this subscription accepts an event."""

        return (
            self.policy.available
            and self.policy.allows(self.user_id, event)
            and (self.correlation_id is None or event.correlation_id == self.correlation_id)
        )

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

    def __init__(self, *, replay_size: int = 256, queue_size: int = 128,
                 policy: EventAccessPolicy | None = None, store: TimelineStore | None = None) -> None:
        if replay_size < 1:
            raise ValueError("replay_size must be positive")
        if queue_size < 1:
            raise ValueError("queue_size must be positive")
        self.policy = policy if policy is not None else UnavailableEventAccessPolicy()
        self.store = store
        self._replay_size = replay_size
        self._queue_size = queue_size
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
            if envelope.id in self._event_ids:
                return False
            resolve_owner = getattr(self.policy, "owner_id", lambda _event: None)
            owner_id = resolve_owner(envelope)
            if self.store is not None and self.policy.available and owner_id is None:
                return False
            if self.store is not None and owner_id is not None:
                stored = await asyncio.to_thread(self.store.store, owner_id, envelope)
                if not stored:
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
        user_id: str,
        last_event_id: str | None = None,
        correlation_id: str | None = None,
    ) -> EventSubscription:
        """Register a subscriber and enqueue replay after ``Last-Event-ID``."""

        if not user_id or not self.policy.available:
            raise RuntimeError("event authorization unavailable")
        normalized_last_id = (last_event_id or "").strip() or None
        normalized_correlation = (correlation_id or "").strip() or None
        async with self._lock:
            if self._closed:
                raise RuntimeError("event hub is closed")
            subscription = EventSubscription(
                user_id=user_id,
                policy=self.policy,
                correlation_id=normalized_correlation,
                max_queue_size=self._queue_size,
            )
            resolve_user_owner = getattr(self.policy, "owner_id_for_user", lambda _user: None)
            owner_id = resolve_user_owner(user_id) if self.store is not None else None
            if self.store is not None and normalized_last_id and owner_id:
                replay = await asyncio.to_thread(
                    self.store.replay,
                    owner_id,
                    normalized_last_id,
                    correlation_id=normalized_correlation,
                    limit=self._replay_size,
                )
            else:
                replay = self._replay_after(normalized_last_id, subscription)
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

    def _replay_after(
        self, last_event_id: str | None, subscription: EventSubscription
    ) -> tuple[EventEnvelope, ...]:
        if last_event_id is None:
            return ()
        events = tuple(event for event in self._events if subscription.matches(event))
        for index, event in enumerate(events):
            if event.id == last_event_id:
                return events[index + 1 :]
        # If the ID fell out of the bounded replay window, replay what remains.
        return events
