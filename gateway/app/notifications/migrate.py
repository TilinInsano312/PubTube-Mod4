"""Apply versioned SQL migrations transactionally under a PostgreSQL lock."""

from pathlib import Path

import psycopg

from ..core.config import settings


def migrate(database_url: str) -> None:
    """Apply each unapplied migration exactly once, including concurrent starts."""
    if not database_url:
        raise ValueError("NOTIFICATIONS_DATABASE_URL is required")
    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(7042026)")
            cursor.execute("CREATE TABLE IF NOT EXISTS notification_schema_migrations (version text PRIMARY KEY)")
            for path in sorted((Path(__file__).parent / "migrations").glob("*.sql")):
                cursor.execute("SELECT 1 FROM notification_schema_migrations WHERE version = %s", (path.name,))
                if cursor.fetchone() is None:
                    cursor.execute(path.read_text(encoding="utf-8"))
                    cursor.execute("INSERT INTO notification_schema_migrations (version) VALUES (%s)", (path.name,))


if __name__ == "__main__":
    migrate(settings.notifications_database_url)
