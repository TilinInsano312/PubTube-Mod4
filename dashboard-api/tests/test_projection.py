"""Contract and isolated PostgreSQL projection tests.

Set DASHBOARD_TEST_DATABASE_URL only to a disposable test database. These tests
never connect to DEV databases and do not assert integration with M3.
"""
import asyncio
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from dashboard_app.projection import ProjectionConflict, ProjectionNotReady, PublicationEvent, PublicationProjection
from dashboard_app.reconciliation import (
    PublicationReconciler, PublicationSnapshot, SnapshotUnavailable, UnavailableSnapshotSource,
)


NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)


def event(**overrides):
    values = dict(event_id=str(uuid4()), publication_id=str(uuid4()), content_id="content",
                  owner_id="owner-a", state="scheduled", scheduled_at=NOW,
                  updated_at=NOW, version=1)
    values.update(overrides)
    return PublicationEvent(**values)


def test_normalized_contract_rejects_missing_owner_and_invalid_timestamps():
    with pytest.raises(ValueError):
        event(owner_id=" ")
    with pytest.raises(ValueError):
        event(scheduled_at=datetime(2026, 12, 12))
    with pytest.raises(ValueError):
        event(version=-1)
    with pytest.raises(ValueError):
        event(state="unknown")


@pytest.fixture
def repository():
    dsn = os.getenv("DASHBOARD_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("isolated DASHBOARD_TEST_DATABASE_URL not provided")
    repo = PublicationProjection(dsn)
    repo.migrate()
    return repo


def test_persistence_order_idempotency_and_owner_isolation(repository):
    owner_a, owner_b = str(uuid4()), str(uuid4())
    first = event(owner_id=owner_a)
    second = event(owner_id=owner_b)
    assert repository.apply(first)
    assert not repository.apply(first)
    assert repository.apply(second)
    completed = replace(first, event_id=str(uuid4()), state="published", version=3,
                        updated_at=NOW + timedelta(minutes=2), published_at=NOW)
    assert repository.apply(completed)
    assert not repository.apply(replace(first, event_id=str(uuid4()), version=2))
    counts_a, rows_a = PublicationProjection(repository.database_url).query(owner_a)
    counts_b, rows_b = repository.query(owner_b)
    assert counts_a == {"scheduled": 0, "published": 1, "failed": 0}
    assert counts_b == {"scheduled": 1, "published": 0, "failed": 0}
    assert [row["publication_id"] for row in rows_a] == [first.publication_id]
    assert [row["publication_id"] for row in rows_b] == [second.publication_id]
    assert repository.query(owner_a, state="failed")[1] == []
    assert repository.query(owner_a, from_at=NOW + timedelta(days=1))[1] == []
    with pytest.raises(ProjectionConflict):
        repository.apply(replace(first, event_id=str(uuid4()), owner_id=owner_b, version=4))
    with pytest.raises(ProjectionConflict):
        repository.apply(replace(first, publication_id=str(uuid4()), owner_id=owner_b))
    assert repository.query(owner_a)[0] == counts_a


def test_empty_owner_rejected_before_access():
    repo = PublicationProjection("postgresql://unused")
    with pytest.raises(ValueError):
        repo.query("")


def test_snapshot_reconciliation_preserves_live_versions_and_survives_restart(repository):
    owner = str(uuid4())
    other_owner = str(uuid4())
    initial = event(owner_id=owner)
    later = replace(initial, event_id=str(uuid4()), version=2, state="published")

    class Source:
        async def fetch_complete_snapshot(self, owner_id):
            assert owner_id == owner
            assert repository.apply(later)
            return PublicationSnapshot(owner, (initial,), "checkpoint-1")

    asyncio.run(PublicationReconciler(Source(), repository).synchronize(owner))
    reopened = PublicationProjection(repository.database_url)
    counts, rows = reopened.query(owner, require_ready=True)
    assert counts["published"] == 1
    assert rows[0]["version"] == 2
    assert not reopened.apply(initial)
    assert reopened.synchronization_state(other_owner) == "unsynchronized"
    assert reopened.query(other_owner)[1] == []


def test_snapshot_conflict_rolls_back_rows_and_readiness(repository):
    owner = str(uuid4())
    own = event(owner_id=owner, publication_id="a-" + str(uuid4()))
    foreign = event(owner_id=str(uuid4()), publication_id="z-" + str(uuid4()))
    repository.apply(foreign)
    conflicting_row = replace(foreign, owner_id=owner, event_id=str(uuid4()))

    with pytest.raises(ProjectionConflict):
        repository.reconcile(owner, (own, conflicting_row), "checkpoint-1")

    assert repository.synchronization_state(owner) == "unsynchronized"
    assert repository.query(owner)[1] == []


def test_unavailable_snapshot_keeps_owner_unsynchronized(repository):
    owner = str(uuid4())

    with pytest.raises(SnapshotUnavailable):
        asyncio.run(PublicationReconciler(UnavailableSnapshotSource(), repository).synchronize(owner))

    with pytest.raises(ProjectionNotReady, match="unsynchronized"):
        repository.query(owner, require_ready=True)
