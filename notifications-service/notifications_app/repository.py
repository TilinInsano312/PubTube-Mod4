"""PostgreSQL repository used by the notification subscriber and HTTP API."""

from datetime import datetime
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, Field


class Notification(BaseModel):
    """Public notification fields."""

    id: UUID
    recipient: UUID
    channel: str
    subject: str
    body: str
    read: bool
    created_at: datetime


class NotificationInput(BaseModel):
    """One recipient and one stable event identifier supplied by the subscriber."""

    event_id: str = Field(min_length=1)
    recipient: UUID
    channel: str = Field(min_length=1)
    subject: str
    body: str


class NotificationRepository:
    """Persist and retrieve notifications in the dedicated Module 4 database."""

    def __init__(self, database_url: str):
        self.database_url = database_url

    def store(self, notification: NotificationInput, *, delivery_channels: tuple[str, ...] = ()) -> bool:
        """Store a delivery; return False if this event/recipient already exists.

        The caller must acknowledge its message only after this call succeeds.
        Database failures propagate so the message can be retried.
        """
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 7042026))",
                    (str(notification.recipient),),
                )
                cursor.execute(
                    """INSERT INTO notifications (id, event_id, recipient, channel, subject, body)
                       VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT (event_id, recipient) DO NOTHING RETURNING id""",
                    (uuid4(), notification.event_id, notification.recipient,
                     notification.channel, notification.subject, notification.body),
                )
                row = cursor.fetchone()
                if row is None:
                    return False
                for channel in delivery_channels:
                    cursor.execute(
                        "INSERT INTO notification_deliveries (notification_id, channel) VALUES (%s, %s)",
                        (row[0], channel),
                    )
                return True

    def stream_after(self, recipient: UUID, last_id: UUID | None, limit: int = 100) -> list[Notification]:
        """Read a durable page after an owner-scoped notification cursor."""
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            with connection.cursor() as cursor:
                sequence = 0
                if last_id is not None:
                    cursor.execute(
                        "SELECT stream_sequence FROM notifications WHERE recipient = %s AND id = %s",
                        (recipient, last_id),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        raise ValueError("unknown stream cursor")
                    sequence = row["stream_sequence"]
                cursor.execute(
                    """SELECT id, recipient, channel, subject, body, read, created_at
                       FROM notifications WHERE recipient = %s AND stream_sequence > %s
                       ORDER BY stream_sequence LIMIT %s""",
                    (recipient, sequence, limit),
                )
                return [Notification.model_validate(row) for row in cursor.fetchall()]

    def list_for_recipient(self, recipient: UUID, unread_only: bool = False,
                           limit: int = 50, offset: int = 0) -> list[Notification]:
        """Return only the recipient's notifications, newest first."""
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT id, recipient, channel, subject, body, read, created_at
                       FROM notifications WHERE recipient = %s AND (%s = false OR read = false)
                       ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
                    (recipient, unread_only, limit, offset),
                )
                return [Notification.model_validate(row) for row in cursor.fetchall()]

    def unread_count(self, recipient: UUID) -> int:
        """Count unread notifications for the authenticated recipient."""
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM notifications WHERE recipient = %s AND read = false", (recipient,))
                return cursor.fetchone()[0]

    def mark_read(self, recipient: UUID, notification_id: UUID) -> bool:
        """Mark one owned notification read, without revealing other users' rows."""
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE notifications SET read = true WHERE recipient = %s AND id = %s RETURNING id",
                    (recipient, notification_id),
                )
                return cursor.fetchone() is not None

    def mark_all_read(self, recipient: UUID) -> int:
        """Mark only this recipient's unread rows and return the number changed."""
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute("UPDATE notifications SET read = true WHERE recipient = %s AND read = false", (recipient,))
                return cursor.rowcount
