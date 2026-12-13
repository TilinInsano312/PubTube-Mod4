"""Durable owner-scoped event timeline storage for the Gateway."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import psycopg
from psycopg.rows import dict_row

from .contracts import EventEnvelope


class TimelineStore(Protocol):
    """Persistence boundary used before RabbitMQ acknowledgements."""

    def initialize(self) -> None: ...

    def store(self, owner_id: str, event: EventEnvelope) -> bool: ...

    def replay(
        self, owner_id: str, last_event_id: str | None, *, correlation_id: str | None, limit: int
    ) -> list[EventEnvelope]: ...


class PostgresTimelineStore:
    """PostgreSQL-backed idempotent timeline with an owner-bound replay cursor."""

    def __init__(self, database_url: str) -> None:
        if not database_url.strip():
            raise ValueError("timeline database URL is required")
        self._database_url = database_url

    def initialize(self) -> None:
        """Apply additive, idempotent schema migration; never drop existing data."""
        migration = Path(__file__).parent / "migrations" / "001_timeline_events.sql"
        with psycopg.connect(self._database_url) as connection:
            connection.execute(migration.read_text(encoding="utf-8"))

    def store(self, owner_id: str, event: EventEnvelope) -> bool:
        """Persist one verified owner's event; reject ownership changes."""
        if not owner_id.strip():
            raise ValueError("verified event owner is required")
        serialized = event.model_dump_json(by_alias=True, exclude_none=True)
        with psycopg.connect(self._database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO m4_timeline_events (event_id, owner_id, envelope)
                       VALUES (%s, %s, %s::jsonb) ON CONFLICT (event_id) DO NOTHING
                       RETURNING event_id""",
                    (event.id, owner_id, serialized),
                )
                if cursor.fetchone() is not None:
                    return True
                cursor.execute(
                    "SELECT owner_id, envelope = %s::jsonb FROM m4_timeline_events WHERE event_id = %s",
                    (serialized, event.id),
                )
                existing = cursor.fetchone()
                if existing is None or existing[0] != owner_id or not existing[1]:
                    raise ValueError("event identity or owner conflicts with persisted timeline")
                return False

    def replay(
        self, owner_id: str, last_event_id: str | None, *, correlation_id: str | None, limit: int = 256
    ) -> list[EventEnvelope]:
        """Read events only for the verified owner after their own cursor."""
        if not owner_id.strip() or not 1 <= limit <= 1000:
            raise ValueError("verified owner and bounded replay limit are required")
        with psycopg.connect(self._database_url, row_factory=dict_row) as connection:
            with connection.cursor() as cursor:
                sequence = 0
                if last_event_id:
                    cursor.execute(
                        "SELECT sequence FROM m4_timeline_events WHERE owner_id = %s AND event_id = %s",
                        (owner_id, last_event_id),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        raise ValueError("unknown owner-scoped timeline cursor")
                    sequence = row["sequence"]
                cursor.execute(
                    """SELECT envelope FROM m4_timeline_events
                       WHERE owner_id = %s AND sequence > %s
                         AND (CAST(%s AS text) IS NULL OR envelope->>'correlationId' = %s)
                       ORDER BY sequence LIMIT %s""",
                    (owner_id, sequence, correlation_id, correlation_id, limit),
                )
                return [EventEnvelope.model_validate(row["envelope"]) for row in cursor.fetchall()]
