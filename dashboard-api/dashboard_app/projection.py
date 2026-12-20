"""Inactive PostgreSQL projection boundary for a future authorized event contract.

Callers must verify event provenance and owner before invoking this repository.
No consumer or HTTP endpoint is connected to this projection by default.
"""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

import psycopg
from psycopg import Cursor
from psycopg.rows import dict_row

State = Literal["scheduled", "published", "failed"]


@dataclass(frozen=True)
class PublicationEvent:
    """Normalized internal contract; not a claim about M3's current events."""

    event_id: str
    publication_id: str
    content_id: str
    owner_id: str
    state: State
    scheduled_at: datetime
    updated_at: datetime
    version: int
    published_at: datetime | None = None

    def __post_init__(self) -> None:
        if not all(isinstance(value, str) and value.strip() for value in (
            self.event_id, self.publication_id, self.content_id, self.owner_id
        )):
            raise ValueError("event, publication, content and owner identifiers are required")
        if self.state not in ("scheduled", "published", "failed"):
            raise ValueError("unsupported publication state")
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 0:
            raise ValueError("version must be a nonnegative integer")
        for timestamp in (self.scheduled_at, self.updated_at, self.published_at):
            if timestamp is not None and (timestamp.tzinfo is None or timestamp.utcoffset() is None):
                raise ValueError("timestamps must be timezone-aware")


class ProjectionConflict(ValueError):
    """An event or publication was already associated with a different identity."""


class ProjectionNotReady(Exception):
    """No authoritative snapshot is known for this owner."""

    def __init__(self, state: str):
        self.state = state


class PublicationProjection:
    """Transactional, owner-scoped projection; no authoritative sync is implied."""

    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("database URL required")
        self.database_url = database_url

    def migrate(self) -> None:
        """Apply the projection schema under an advisory transaction lock."""
        migrations = sorted((Path(__file__).parent / "migrations").glob("*.sql"))
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(7042027)")
                cursor.execute("CREATE TABLE IF NOT EXISTS dashboard_schema_migrations (version text PRIMARY KEY)")
                for migration in migrations:
                    cursor.execute("SELECT 1 FROM dashboard_schema_migrations WHERE version = %s", (migration.name,))
                    if cursor.fetchone() is None:
                        cursor.execute(migration.read_text(encoding="utf-8"))
                        cursor.execute("INSERT INTO dashboard_schema_migrations (version) VALUES (%s)", (migration.name,))

    def apply(self, event: PublicationEvent) -> bool:
        """Apply a newer event atomically; return False for duplicate or stale events.

        Event IDs and publication IDs are globally unique. A conflict in identity
        causes rollback; messages may only be acknowledged after a successful call.
        """
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                self._lock_owner(cursor, event.owner_id)
                return self._apply(cursor, event)

    @staticmethod
    def _lock_owner(cursor: Cursor, owner_id: str) -> None:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (owner_id,))

    @staticmethod
    def _apply(cursor: Cursor, event: PublicationEvent) -> bool:
        # Serialize even the first concurrent insertion of a publication.
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (event.publication_id,))
        cursor.execute("SELECT publication_id, owner_id FROM m4_publication_events WHERE event_id = %s", (event.event_id,))
        existing_event = cursor.fetchone()
        if existing_event:
            if existing_event != (event.publication_id, event.owner_id):
                raise ProjectionConflict("event identity conflict")
            return False
        cursor.execute("SELECT owner_id, version FROM m4_publications WHERE publication_id = %s FOR UPDATE", (event.publication_id,))
        existing = cursor.fetchone()
        if existing and existing[0] != event.owner_id:
            raise ProjectionConflict("publication ownership conflict")
        cursor.execute("INSERT INTO m4_publication_events (event_id, publication_id, owner_id) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING RETURNING event_id", (event.event_id, event.publication_id, event.owner_id))
        if cursor.fetchone() is None:
            # A simultaneous event-id collision for another publication is unsafe.
            raise ProjectionConflict("event identity conflict")
        if existing and existing[1] >= event.version:
            return False
        cursor.execute("""INSERT INTO m4_publications
            (publication_id, content_id, owner_id, state, scheduled_at, published_at, updated_at, event_id, version)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (publication_id) DO UPDATE SET content_id = EXCLUDED.content_id,
            state = EXCLUDED.state, scheduled_at = EXCLUDED.scheduled_at,
            published_at = EXCLUDED.published_at, updated_at = EXCLUDED.updated_at,
            event_id = EXCLUDED.event_id, version = EXCLUDED.version""",
            (event.publication_id, event.content_id, event.owner_id, event.state,
             event.scheduled_at, event.published_at, event.updated_at, event.event_id, event.version))
        return True

    def reconcile(self, owner_id: str, events: tuple[PublicationEvent, ...], watermark: str) -> None:
        """Apply a complete authorized snapshot and persist its checkpoint atomically.

        The source must cover the owner's history through watermark. Versions
        already applied from the live feed take precedence over older rows.
        """
        if not owner_id.strip() or not watermark.strip():
            raise ValueError("verified owner and snapshot watermark required")
        if any(event.owner_id != owner_id for event in events):
            raise ProjectionConflict("snapshot ownership conflict")
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                self._lock_owner(cursor, owner_id)
                for event in sorted(events, key=lambda row: row.publication_id):
                    self._apply(cursor, event)
                cursor.execute("""
                    INSERT INTO m4_dashboard_sync (owner_id, state, watermark)
                    VALUES (%s, 'ready', %s)
                    ON CONFLICT (owner_id) DO UPDATE
                    SET state = 'ready', watermark = EXCLUDED.watermark, updated_at = now()
                """, (owner_id, watermark))

    def query(self, owner_id: str, *, from_at: datetime | None = None,
              to_at: datetime | None = None, state: State | None = None,
              limit: int = 50, offset: int = 0, require_ready: bool = False) -> tuple[dict[str, int], list[dict]]:
        """Return unpaginated counts and a page, scoped to a verified owner.

        Both date bounds are inclusive and refer to the scheduled timestamp.
        """
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("verified owner is required")
        if state is not None and state not in ("scheduled", "published", "failed"):
            raise ValueError("unsupported publication state")
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("invalid pagination")
        for value in (from_at, to_at):
            if value is not None and (value.tzinfo is None or value.utcoffset() is None):
                raise ValueError("timestamps must be timezone-aware")
        if from_at and to_at and from_at > to_at:
            raise ValueError("invalid date range")
        # Build only fixed clauses; all values remain parameterized.
        clauses = ["owner_id = %s"]
        args: list = [owner_id]
        if from_at is not None:
            clauses.append("scheduled_at >= %s")
            args.append(from_at)
        if to_at is not None:
            clauses.append("scheduled_at <= %s")
            args.append(to_at)
        if state is not None:
            clauses.append("state = %s")
            args.append(state)
        where = " AND ".join(clauses)
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                if require_ready:
                    cursor.execute("SELECT state FROM m4_dashboard_sync WHERE owner_id = %s", (owner_id,))
                    sync = cursor.fetchone()
                    if sync is None or sync["state"] != "ready":
                        raise ProjectionNotReady(sync["state"] if sync else "unsynchronized")
                cursor.execute("SELECT state, count(*) AS total FROM m4_publications WHERE " + where + " GROUP BY state", args)
                counts = {key: 0 for key in ("scheduled", "published", "failed")}
                counts.update({row["state"]: row["total"] for row in cursor.fetchall()})
                cursor.execute("SELECT * FROM m4_publications WHERE " + where + " ORDER BY scheduled_at DESC, publication_id LIMIT %s OFFSET %s", [*args, limit, offset])
                return counts, cursor.fetchall()

    def synchronization_state(self, owner_id: str) -> str:
        """Read synchronization status; absence means no authoritative snapshot."""
        if not owner_id.strip():
            raise ValueError("verified owner required")
        with psycopg.connect(self.database_url) as connection:
            row = connection.execute("SELECT state FROM m4_dashboard_sync WHERE owner_id = %s", (owner_id,)).fetchone()
            return row[0] if row else "unsynchronized"

    def set_synchronization_state(self, owner_id: str, state: str) -> None:
        """Trusted reconciler only; never expose this operation via HTTP."""
        if not owner_id.strip() or state not in ("syncing", "ready", "pending", "error"):
            raise ValueError("invalid synchronization state")
        with psycopg.connect(self.database_url) as connection:
            connection.execute("""INSERT INTO m4_dashboard_sync (owner_id, state) VALUES (%s, %s)
                ON CONFLICT (owner_id) DO UPDATE SET state=excluded.state, updated_at=now()""", (owner_id, state))

    def ping(self) -> None:
        with psycopg.connect(self.database_url, connect_timeout=3) as connection:
            connection.execute("SELECT 1 FROM m4_dashboard_sync LIMIT 1")
            connection.execute("SELECT 1 FROM m4_publications LIMIT 1")
            connection.execute("SELECT 1 FROM m4_publication_events LIMIT 1")

    def report_snapshot(self, owner_id: str, *, from_at: datetime | None, to_at: datetime | None,
                        state: State | None, max_rows: int) -> tuple[dict[str, int], list[dict]]:
        """Read counts and every detail row from one ready, repeatable-read snapshot."""
        if not owner_id or max_rows < 1:
            raise ValueError('invalid report scope')
        clauses = ['owner_id = %s']
        args: list = [owner_id]
        if from_at is not None:
            clauses.append('scheduled_at >= %s')
            args.append(from_at)
        if to_at is not None:
            clauses.append('scheduled_at <= %s')
            args.append(to_at)
        if state is not None:
            if state not in ('scheduled', 'published', 'failed'):
                raise ValueError('invalid state')
            clauses.append('state = %s')
            args.append(state)
        where = ' AND '.join(clauses)
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            with connection.cursor() as cursor:
                cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                cursor.execute('SELECT state FROM m4_dashboard_sync WHERE owner_id = %s', (owner_id,))
                sync = cursor.fetchone()
                if sync is None or sync['state'] != 'ready':
                    raise ProjectionNotReady(sync['state'] if sync else 'unsynchronized')
                cursor.execute('SELECT state, count(*) AS total FROM m4_publications WHERE ' + where + ' GROUP BY state', args)
                counts = {'scheduled': 0, 'published': 0, 'failed': 0}
                counts.update({row['state']: row['total'] for row in cursor.fetchall()})
                if sum(counts.values()) > max_rows:
                    raise OverflowError('REPORT_ROWS_LIMIT')
                cursor.execute('SELECT publication_id, content_id, state, scheduled_at, published_at FROM m4_publications WHERE ' + where +
                               ' ORDER BY scheduled_at DESC, publication_id LIMIT %s', [*args, max_rows + 1])
                rows = cursor.fetchall()
                if len(rows) > max_rows:
                    raise OverflowError('REPORT_ROWS_LIMIT')
                return counts, rows
