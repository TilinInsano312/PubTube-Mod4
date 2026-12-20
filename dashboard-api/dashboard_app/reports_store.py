"""PostgreSQL ownership and durable scheduling for PDF reports."""

from __future__ import annotations

import calendar
import hashlib
from pathlib import Path
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, model_validator


class ScheduleInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    frequency: str
    local_time: time
    timezone: str = Field(max_length=100)
    day_of_week: int | None = Field(default=None, ge=0, le=6)
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    period_definition: str = "previous_day"
    filters: dict = Field(default_factory=dict)
    enabled: bool = True
    email_delivery_enabled: bool = False

    @model_validator(mode="after")
    def check(self):
        if self.frequency not in (
            "daily",
            "weekly",
            "monthly",
        ) or self.period_definition not in (
            "previous_day",
            "previous_week",
            "previous_month",
        ):
            raise ValueError("invalid frequency or period")
        if self.frequency == "weekly" and self.day_of_week is None:
            raise ValueError("day_of_week required")
        if self.frequency == "monthly" and self.day_of_month is None:
            raise ValueError("day_of_month required")
        if self.local_time.tzinfo is not None:
            raise ValueError("local_time must not have timezone")
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("invalid timezone") from exc
        if set(self.filters) - {"state"} or self.filters.get("state") not in (
            None,
            "scheduled",
            "published",
            "failed",
        ):
            raise ValueError("invalid filters")
        return self


def next_occurrence(schedule: ScheduleInput, after: datetime) -> datetime:
    """Skip nonexistent local times; use first fold for ambiguous local times."""
    zone = ZoneInfo(schedule.timezone)
    local = after.astimezone(zone)
    for delta in range(370):
        day = local.date() + timedelta(days=delta)
        if schedule.frequency == "weekly" and day.weekday() != schedule.day_of_week:
            continue
        if schedule.frequency == "monthly" and day.day != min(
            schedule.day_of_month or 1, calendar.monthrange(day.year, day.month)[1]
        ):
            continue
        candidate = datetime.combine(day, schedule.local_time, zone).replace(fold=0)
        utc = candidate.astimezone(UTC)
        if utc.astimezone(zone).replace(tzinfo=None) != candidate.replace(tzinfo=None):
            continue
        if utc > after:
            return utc
    raise ValueError("no valid occurrence in one year")


class ReportStore:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def migrate(self) -> None:
        migration = Path(__file__).parent / "migrations" / "004_reports.sql"
        with psycopg.connect(self.dsn) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(7042027)")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS dashboard_schema_migrations (version text PRIMARY KEY)"
            )
            if (
                conn.execute(
                    "SELECT 1 FROM dashboard_schema_migrations WHERE version=%s",
                    (migration.name,),
                ).fetchone()
                is None
            ):
                conn.execute(migration.read_text(encoding="utf-8"))
                conn.execute(
                    "INSERT INTO dashboard_schema_migrations (version) VALUES (%s)",
                    (migration.name,),
                )

    @staticmethod
    def period_for(
        definition: str, instant: datetime, timezone_name: str
    ) -> tuple[datetime, datetime]:
        local = instant.astimezone(ZoneInfo(timezone_name))
        today = local.date()
        if definition == "previous_day":
            start_day, end_day = today - timedelta(days=1), today
        elif definition == "previous_week":
            end_day = today - timedelta(days=today.weekday())
            start_day = end_day - timedelta(days=7)
        elif definition == "previous_month":
            end_day = today.replace(day=1)
            start_day = (end_day - timedelta(days=1)).replace(day=1)
        else:
            raise ValueError("invalid period")
        zone = ZoneInfo(timezone_name)
        start = datetime.combine(start_day, time.min, zone).astimezone(UTC)
        end = datetime.combine(end_day, time.min, zone).astimezone(UTC) - timedelta(
            microseconds=1
        )
        return start, end

    def create_schedule(
        self, owner: str, body: ScheduleInput, max_schedules: int
    ) -> dict:
        next_run = next_occurrence(body, datetime.now(UTC)) if body.enabled else None
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 7))", (owner,)
            )
            count = conn.execute(
                "SELECT count(*) AS n FROM m4_report_schedules WHERE owner_id=%s",
                (owner,),
            ).fetchone()["n"]
            if count >= max_schedules:
                raise OverflowError("schedule limit")
            row = conn.execute(
                """INSERT INTO m4_report_schedules
                (id,owner_id,name,frequency,local_time,timezone,day_of_week,day_of_month,period_definition,filters,enabled,email_delivery_enabled,next_run_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (
                    uuid4(),
                    owner,
                    body.name,
                    body.frequency,
                    body.local_time,
                    body.timezone,
                    body.day_of_week,
                    body.day_of_month,
                    body.period_definition,
                    Jsonb(body.filters),
                    body.enabled,
                    body.email_delivery_enabled,
                    next_run,
                ),
            ).fetchone()
            return row

    def list_schedules(self, owner: str, limit: int, offset: int) -> list[dict]:
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            return conn.execute(
                "SELECT * FROM m4_report_schedules WHERE owner_id=%s ORDER BY created_at DESC LIMIT %s OFFSET %s",
                (owner, limit, offset),
            ).fetchall()

    def get_schedule(self, owner: str, schedule_id: UUID) -> dict | None:
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            return conn.execute(
                "SELECT * FROM m4_report_schedules WHERE owner_id=%s AND id=%s",
                (owner, schedule_id),
            ).fetchone()

    def update_schedule(
        self, owner: str, schedule_id: UUID, patch: dict
    ) -> dict | None:
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            current = conn.execute(
                "SELECT * FROM m4_report_schedules WHERE owner_id=%s AND id=%s FOR UPDATE",
                (owner, schedule_id),
            ).fetchone()
            if current is None:
                return None
            data = {key: current[key] for key in ScheduleInput.model_fields}
            data.update(patch)
            body = ScheduleInput.model_validate(data)
            next_run = (
                next_occurrence(body, datetime.now(UTC)) if body.enabled else None
            )
            return conn.execute(
                """UPDATE m4_report_schedules SET name=%s, frequency=%s, local_time=%s, timezone=%s,
                day_of_week=%s, day_of_month=%s, period_definition=%s, filters=%s, enabled=%s,
                email_delivery_enabled=%s, next_run_at=%s, updated_at=now() WHERE id=%s RETURNING *""",
                (
                    body.name,
                    body.frequency,
                    body.local_time,
                    body.timezone,
                    body.day_of_week,
                    body.day_of_month,
                    body.period_definition,
                    Jsonb(body.filters),
                    body.enabled,
                    body.email_delivery_enabled,
                    next_run,
                    schedule_id,
                ),
            ).fetchone()

    def delete_schedule(self, owner: str, schedule_id: UUID) -> bool:
        with psycopg.connect(self.dsn) as conn:
            return (
                conn.execute(
                    "DELETE FROM m4_report_schedules WHERE owner_id=%s AND id=%s RETURNING id",
                    (owner, schedule_id),
                ).fetchone()
                is not None
            )

    def create_run(
        self,
        owner: str,
        schedule_id: UUID,
        trigger: str,
        instant: datetime,
        period_from: datetime,
        period_to: datetime,
        correlation: str,
        email: bool,
    ) -> UUID:
        run_id = uuid4()
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                """INSERT INTO m4_report_runs
                (id,schedule_id,owner_id,trigger_type,scheduled_for,period_from,period_to,generation_status,delivery_status,started_at,correlation_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,'running',%s,now(),%s)""",
                (
                    run_id,
                    schedule_id,
                    owner,
                    trigger,
                    instant,
                    period_from,
                    period_to,
                    "pending" if email else "not_requested",
                    correlation[:128],
                ),
            )
        return run_id

    def finish_run(
        self,
        owner: str,
        run_id: UUID,
        pdf: bytes | None,
        error: str | None,
        retention_days: int = 30,
    ):
        with psycopg.connect(self.dsn) as conn:
            if pdf:
                artifact_id = uuid4()
                conn.execute(
                    """INSERT INTO m4_report_artifacts
                    (id,run_id,owner_id,filename,content_type,size_bytes,checksum,content,expires_at)
                    VALUES (%s,%s,%s,%s,'application/pdf',%s,%s,%s,now()+(%s * interval '1 day'))""",
                    (
                        artifact_id,
                        run_id,
                        owner,
                        f"pubtube-report-{run_id}.pdf",
                        len(pdf),
                        hashlib.sha256(pdf).hexdigest(),
                        pdf,
                        retention_days,
                    ),
                )
                conn.execute(
                    "UPDATE m4_report_runs SET generation_status='generated', artifact_id=%s, finished_at=now(), delivery_status=CASE WHEN delivery_status='pending' THEN 'blocked' ELSE delivery_status END, last_error_code=CASE WHEN delivery_status='pending' THEN 'RECIPIENT_UNAVAILABLE' ELSE NULL END WHERE id=%s AND owner_id=%s",
                    (artifact_id, run_id, owner),
                )
            else:
                conn.execute(
                    "UPDATE m4_report_runs SET generation_status='blocked', delivery_status=CASE WHEN delivery_status='pending' THEN 'blocked' ELSE delivery_status END, finished_at=now(), last_error_code=%s WHERE id=%s AND owner_id=%s",
                    ((error or "SOURCE_UNAVAILABLE")[:100], run_id, owner),
                )

    def set_delivery(
        self, owner: str, run_id: UUID, status: str, error_code: str | None
    ) -> None:
        if status not in ("sent", "blocked", "failed", "retry_wait"):
            raise ValueError("invalid delivery status")
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                "UPDATE m4_report_runs SET delivery_status=%s, last_error_code=%s WHERE id=%s AND owner_id=%s",
                (status, error_code, run_id, owner),
            )

    def list_runs(self, owner: str, limit: int, offset: int) -> list[dict]:
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            return conn.execute(
                "SELECT * FROM m4_report_runs WHERE owner_id=%s ORDER BY created_at DESC LIMIT %s OFFSET %s",
                (owner, limit, offset),
            ).fetchall()

    def get_run(self, owner: str, run_id: UUID) -> dict | None:
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            return conn.execute(
                "SELECT * FROM m4_report_runs WHERE owner_id=%s AND id=%s",
                (owner, run_id),
            ).fetchone()

    def get_artifact(self, owner: str, run_id: UUID) -> bytes | None:
        with psycopg.connect(self.dsn) as conn:
            row = conn.execute(
                """SELECT a.content,a.checksum FROM m4_report_artifacts a JOIN m4_report_runs r ON r.id=a.run_id
                WHERE r.id=%s AND r.owner_id=%s AND a.owner_id=%s AND a.expires_at>now() AND r.generation_status='generated' """,
                (run_id, owner, owner),
            ).fetchone()
            if row is None:
                return None
            content = bytes(row[0])
            return content if hashlib.sha256(content).hexdigest() == row[1] else None

    def claim_due(self, limit: int) -> list[dict]:
        """Claim due slots transactionally; scheduled runs need fresh owner authorization."""
        claimed = []
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            rows = conn.execute(
                """SELECT * FROM m4_report_schedules WHERE enabled AND next_run_at<=now()
                ORDER BY next_run_at FOR UPDATE SKIP LOCKED LIMIT %s""",
                (limit,),
            ).fetchall()
            for row in rows:
                scheduled_for = row["next_run_at"]
                body = ScheduleInput.model_validate(
                    {key: row[key] for key in ScheduleInput.model_fields}
                )
                next_run = next_occurrence(body, max(datetime.now(UTC), scheduled_for))
                start, end = self.period_for(
                    row["period_definition"], scheduled_for, row["timezone"]
                )
                run = conn.execute(
                    """INSERT INTO m4_report_runs
                    (id,schedule_id,owner_id,trigger_type,scheduled_for,period_from,period_to,generation_status,delivery_status,last_error_code,finished_at)
                    VALUES (%s,%s,%s,'scheduled',%s,%s,%s,'blocked',%s,'OWNER_AUTHORIZATION_UNAVAILABLE',now())
                    ON CONFLICT DO NOTHING RETURNING id""",
                    (
                        uuid4(),
                        row["id"],
                        row["owner_id"],
                        scheduled_for,
                        start,
                        end,
                        "blocked" if row["email_delivery_enabled"] else "not_requested",
                    ),
                ).fetchone()
                conn.execute(
                    "UPDATE m4_report_schedules SET next_run_at=%s,updated_at=now() WHERE id=%s",
                    (next_run, row["id"]),
                )
                if run:
                    claimed.append(run)
        return claimed

    def purge_expired(self) -> int:
        with psycopg.connect(self.dsn) as conn:
            conn.execute("""UPDATE m4_report_runs SET artifact_id=NULL, generation_status='cancelled',
                last_error_code='ARTIFACT_EXPIRED' WHERE artifact_id IN
                (SELECT id FROM m4_report_artifacts WHERE expires_at<=now())""")
            result = conn.execute(
                "DELETE FROM m4_report_artifacts WHERE expires_at<=now()"
            )
            return result.rowcount
