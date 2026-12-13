"""PostgreSQL integration tests; require a dedicated disposable *_test database."""

import asyncio
import os
from urllib.parse import urlparse
from uuid import uuid4

import pytest

from app.events.access import ContractOwnerEventAccessPolicy
from app.events.contracts import EventEnvelope
from app.events.hub import EventHub
from app.events.timeline_store import PostgresTimelineStore


def event(event_id: str, correlation_id: str, owner: str) -> EventEnvelope:
    return EventEnvelope.model_validate({
        "id": event_id,
        "type": "m1.video.uploaded",
        "version": 1,
        "timestamp": "2026-12-13T00:00:00Z",
        "correlationId": correlation_id,
        "source": "module1-content",
        "payload": {"contentId": str(uuid4()), "ownerId": owner},
    })


@pytest.fixture
def store():
    url = os.getenv("M4_TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("M4_TEST_DATABASE_URL not set; no database was modified")
    parsed = urlparse(url)
    if parsed.hostname not in {"localhost", "127.0.0.1", "pg", "postgres"} or not parsed.path.endswith("_test"):
        pytest.fail("timeline integration tests require an isolated test hostname and *_test database")
    repository = PostgresTimelineStore(url)
    repository.initialize()
    return repository


def test_postgres_timeline_is_idempotent_durable_and_owner_scoped(store):
    alice, bob = str(uuid4()), str(uuid4())
    first = event(f"test-{uuid4()}", "corr-a", alice)
    other = event(f"test-{uuid4()}", "corr-b", bob)
    later = event(f"test-{uuid4()}", "corr-a", alice)

    assert store.store(alice, first) is True
    assert store.store(alice, first) is False
    assert store.store(bob, other) is True
    # A fresh repository represents a process restart; PostgreSQL holds replay state.
    restarted = PostgresTimelineStore(store._database_url)
    assert restarted.store(alice, later) is True
    assert [item.id for item in restarted.replay(alice, first.id, correlation_id=None, limit=10)] == [later.id]
    assert restarted.replay(alice, None, correlation_id="corr-b", limit=10) == []
    with pytest.raises(ValueError, match="owner-scoped"):
        restarted.replay(alice, other.id, correlation_id=None, limit=10)
    with pytest.raises(ValueError, match="conflicts"):
        restarted.store(bob, first)


def test_durable_hub_persists_before_ack_and_replays_after_recreation(store):
    owner = str(uuid4())
    policy = ContractOwnerEventAccessPolicy({"module1-content"}, enabled=True)
    original = EventHub(policy=policy, store=store)
    incoming = event(f"test-{uuid4()}", "corr-durable", owner)

    async def publish_and_replay():
        assert await original.publish(incoming) is True
        assert await original.publish(incoming) is False
        unowned = event(f"test-{uuid4()}", "corr-private", owner)
        unowned = EventEnvelope.model_validate({**unowned.model_dump(by_alias=True), "payload": {"contentId": "test"}})
        assert await original.publish(unowned) is False
        restarted = EventHub(policy=policy, store=PostgresTimelineStore(store._database_url))
        subscription = await restarted.subscribe(user_id=owner, last_event_id=incoming.id)
        await restarted.publish(event(f"test-{uuid4()}", "corr-durable", owner))
        live = await subscription.get()
        await restarted.unsubscribe(subscription)
        replay = await restarted.subscribe(user_id=owner, last_event_id=incoming.id)
        historical = await replay.get()
        await restarted.unsubscribe(replay)
        return live, historical

    live, historical = asyncio.run(publish_and_replay())
    assert live.id == historical.id
    assert live.correlation_id == "corr-durable"


def test_owner_contract_denies_untrusted_source_or_missing_identity():
    policy = ContractOwnerEventAccessPolicy({"module1-content"}, enabled=True)
    valid = event("valid", "same-correlation", "alice")
    untrusted = EventEnvelope.model_validate({**valid.model_dump(by_alias=True), "source": "unknown"})
    no_owner_data = EventEnvelope.model_validate({**valid.model_dump(by_alias=True), "payload": {"contentId": "content"}})

    assert policy.allows("alice", valid)
    assert not policy.allows("bob", valid)
    assert not policy.allows("alice", untrusted)
    assert not policy.allows("alice", no_owner_data)

