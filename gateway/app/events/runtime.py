"""Lifecycle composition for the event hub and its configured source."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.config import Settings
from .hub import EventHub
from .notifications import NotificationSubscriber
from .source import EventSource, MockEventSource, RabbitMQEventSource


@dataclass
class EventRuntime:
    """Own the event hub and source for one FastAPI application instance."""

    hub: EventHub
    source: EventSource
    notifications: NotificationSubscriber | None = None

    async def start(self) -> None:
        await self.source.start()

    async def stop(self) -> None:
        await self.source.stop()
        await self.hub.close()

    @property
    def source_name(self) -> str:
        return self.source.name


def build_event_runtime(settings: Settings) -> EventRuntime:
    """Build the configured source without coupling it to the HTTP route."""

    notifications = NotificationSubscriber()
    hub = EventHub(
        replay_size=settings.events_replay_size,
        queue_size=settings.events_subscription_queue_size,
        notification_subscriber=notifications,
    )
    if settings.events_source == "rabbitmq":
        source: EventSource = RabbitMQEventSource(
            hub,
            url=settings.rabbitmq_url,
            exchange_name=settings.rabbitmq_exchange,
            queue_name=settings.rabbitmq_queue,
            routing_keys=settings.rabbitmq_routing_key_list,
            prefetch_count=settings.rabbitmq_prefetch_count,
            reconnect_seconds=settings.rabbitmq_reconnect_seconds,
        )
    else:
        source = MockEventSource(
            hub,
            interval_seconds=settings.events_mock_interval_seconds,
        )
    return EventRuntime(hub=hub, source=source, notifications=notifications)
