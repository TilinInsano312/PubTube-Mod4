"""Lifecycle composition for the event hub and its configured source."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.config import Settings
from .access import ContractOwnerEventAccessPolicy, UnavailableEventAccessPolicy
from .hub import EventHub
from .source import EventSource, MockEventSource, RabbitMQEventSource
from .timeline_store import PostgresTimelineStore


@dataclass
class EventRuntime:
    """Own the event hub and source for one FastAPI application instance."""

    hub: EventHub
    source: EventSource
    store: PostgresTimelineStore | None = None

    async def start(self) -> None:
        if self.store is not None:
            import asyncio
            await asyncio.to_thread(self.store.initialize)
        await self.source.start()

    async def stop(self) -> None:
        await self.source.stop()
        await self.hub.close()

    @property
    def source_name(self) -> str:
        return self.source.name


def build_event_runtime(settings: Settings) -> EventRuntime:
    """Build the configured source without coupling it to the HTTP route."""

    trusted_sources = {value.strip() for value in settings.event_owner_trusted_sources.split(",") if value.strip()}
    policy = (
        ContractOwnerEventAccessPolicy(trusted_sources, enabled=settings.event_owner_contract_enabled)
        if settings.event_owner_contract_enabled and trusted_sources
        else UnavailableEventAccessPolicy()
    )
    store = PostgresTimelineStore(settings.timeline_database_url) if settings.timeline_database_url else None
    if settings.events_source == "rabbitmq" and (store is None or not policy.available):
        raise ValueError("RabbitMQ timeline consumption requires durable storage and a verified owner contract")
    hub = EventHub(
        replay_size=settings.events_replay_size,
        queue_size=settings.events_subscription_queue_size,
        policy=policy,
        store=store,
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
            provisioned=True,
        )
    else:
        source = MockEventSource(
            hub,
            interval_seconds=settings.events_mock_interval_seconds,
        )
    return EventRuntime(hub=hub, source=source, store=store)
