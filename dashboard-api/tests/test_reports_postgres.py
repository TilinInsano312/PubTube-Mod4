"""Opt-in integration tests; use only a disposable PostgreSQL database."""

import os
from datetime import datetime, time, timezone
from uuid import uuid4

import pytest

from dashboard_app.reports_store import ReportStore, ScheduleInput

DSN = os.getenv("REPORTS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DSN, reason="disposable REPORTS_TEST_DATABASE_URL required"
)


def test_migration_isolation_and_artifact_integrity():
    store = ReportStore(DSN)
    store.migrate()
    store.migrate()
    owner_a, owner_b = f"test-{uuid4()}", f"test-{uuid4()}"
    schedule = store.create_schedule(
        owner_a,
        ScheduleInput(
            name="Diario",
            frequency="daily",
            local_time=time(9),
            timezone="America/Santiago",
        ),
        2,
    )
    assert store.get_schedule(owner_b, schedule["id"]) is None
    changed = store.update_schedule(owner_a, schedule["id"], {"enabled": False})
    assert changed["next_run_at"] is None
    now = datetime.now(timezone.utc)
    run_id = store.create_run(
        owner_a, schedule["id"], "manual", now, now, now, "test", True
    )
    pdf = b"%PDF-1.4\nfixture\n%%EOF"
    store.finish_run(owner_a, run_id, pdf, None)
    assert store.get_artifact(owner_a, run_id) == pdf
    assert store.get_artifact(owner_b, run_id) is None
    assert store.get_run(owner_a, run_id)["delivery_status"] == "blocked"
    assert store.get_run(owner_b, run_id) is None
    assert store.delete_schedule(owner_b, schedule["id"]) is False
    assert store.delete_schedule(owner_a, schedule["id"]) is True
    assert store.get_run(owner_a, run_id)["schedule_id"] is None


def test_due_slot_claimed_once_and_authorization_blocked():
    import psycopg
    from datetime import timedelta

    store = ReportStore(DSN)
    store.migrate()
    owner = f"test-{uuid4()}"
    schedule = store.create_schedule(
        owner,
        ScheduleInput(
            name="Scheduler",
            frequency="daily",
            local_time=time(9),
            timezone="America/Santiago",
        ),
        2,
    )
    due = datetime.now(timezone.utc) - timedelta(minutes=1)
    with psycopg.connect(DSN) as conn:
        conn.execute(
            "UPDATE m4_report_schedules SET next_run_at=%s WHERE id=%s",
            (due, schedule["id"]),
        )
    claimed = store.claim_due(10)
    assert (
        len(
            [
                row
                for row in claimed
                if row["id"] in {run["id"] for run in store.list_runs(owner, 10, 0)}
            ]
        )
        == 1
    )
    assert store.claim_due(10) == []
    run = store.list_runs(owner, 10, 0)[0]
    assert run["generation_status"] == "blocked"
    assert run["last_error_code"] == "OWNER_AUTHORIZATION_UNAVAILABLE"


def test_retention_hides_expired_artifact():
    import psycopg
    from datetime import timedelta

    store = ReportStore(DSN)
    store.migrate()
    owner = f"test-{uuid4()}"
    schedule = store.create_schedule(
        owner,
        ScheduleInput(
            name="Retención", frequency="daily", local_time=time(9), timezone="UTC"
        ),
        2,
    )
    now = datetime.now(timezone.utc)
    run_id = store.create_run(
        owner, schedule["id"], "manual", now, now, now, "test", False
    )
    store.finish_run(owner, run_id, b"%PDF-test", None)
    with psycopg.connect(DSN) as conn:
        conn.execute(
            "UPDATE m4_report_artifacts SET expires_at=%s WHERE run_id=%s",
            (now - timedelta(days=1), run_id),
        )
    assert store.get_artifact(owner, run_id) is None
    assert store.purge_expired() >= 1
    run = store.get_run(owner, run_id)
    assert run["generation_status"] == "cancelled"
    assert run["artifact_id"] is None
