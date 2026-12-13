"""Optional integration tests against an explicitly disposable PostgreSQL database."""
import os
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import psycopg
import pytest

from notifications_app.repository import NotificationInput, NotificationRepository


@pytest.fixture
def repository():
    url = os.getenv("M4_TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("M4_TEST_DATABASE_URL is not set; no database was modified")
    parsed = urlparse(url)
    if parsed.path != "/m4_isolated_test" or parsed.hostname not in {"localhost", "127.0.0.1"}:
        pytest.fail("integration tests require the dedicated m4_isolated_test database")
    migration = Path(__file__).parents[1] / "notifications_app/migrations/001_notifications.sql"
    sql = migration.read_text().replace("CREATE TABLE notifications", "CREATE TABLE IF NOT EXISTS notifications")
    sql = sql.replace("CREATE INDEX notifications", "CREATE INDEX IF NOT EXISTS notifications")
    stream_migration = Path(__file__).parents[1] / "notifications_app/migrations/002_notification_stream.sql"
    with psycopg.connect(url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql)
            cursor.execute(stream_migration.read_text())
    return NotificationRepository(url)


def test_real_postgres_persistence_idempotency_and_isolation(repository):
    alice, bob = uuid4(), uuid4()
    event = NotificationInput(event_id=str(uuid4()), recipient=alice, channel="in-app", subject="Test", body="Test only")
    assert repository.store(event) is True
    assert repository.store(event) is False
    assert len(repository.list_for_recipient(alice)) == 1
    assert repository.list_for_recipient(bob) == []
    assert repository.unread_count(alice) == 1
    notification_id = repository.list_for_recipient(alice)[0].id
    assert repository.mark_read(bob, notification_id) is False
    assert repository.unread_count(alice) == 1
    assert repository.mark_read(alice, notification_id) is True
    assert repository.unread_count(alice) == 0
    assert repository.list_for_recipient(alice, unread_only=True) == []


def test_real_postgres_durable_stream_cursor_is_private_and_survives_repository_restart(repository):
    alice, bob = uuid4(), uuid4()
    first = NotificationInput(event_id=str(uuid4()), recipient=alice, channel="in-app", subject="First", body="Test")
    other = NotificationInput(event_id=str(uuid4()), recipient=bob, channel="in-app", subject="Private", body="Test")
    second = NotificationInput(event_id=str(uuid4()), recipient=alice, channel="in-app", subject="Second", body="Test")

    assert repository.store(first)
    assert repository.store(other)
    alice_first = repository.stream_after(alice, None)
    assert [item.subject for item in alice_first] == ["First"]
    cursor = alice_first[-1].id
    assert repository.stream_after(bob, None)[0].subject == "Private"
    assert repository.store(second)

    # A new repository object models process restart; the cursor and replay come from PostgreSQL.
    restarted_repository = NotificationRepository(repository.database_url)
    replay = restarted_repository.stream_after(alice, cursor)
    assert [item.subject for item in replay] == ["Second"]
    with pytest.raises(ValueError, match="unknown stream cursor"):
        restarted_repository.stream_after(bob, cursor)
