"""Durable per-notification, recipient and channel delivery intents."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from .delivery_events import NormalizedNotification

DELIVERY_CHANNELS = frozenset({"email", "webhook:discord", "webhook:slack"})


@dataclass(frozen=True, slots=True)
class DeliveryIntent:
    id: UUID
    notification_id: UUID
    recipient_id: UUID
    channel: str
    event_type: str
    payload: dict[str, object]
    correlation_id: str
    attempt_count: int = 0
    next_attempt_at: datetime | None = None


class DeliveryOutbox(Protocol):
    """Storage boundary; implementations must commit enqueue before broker ACK."""

    def enqueue_many(self, intents: Iterable[DeliveryIntent]) -> int: ...

    def claim_due(self, limit: int = 20, lease_seconds: float = 60) -> list[DeliveryIntent]: ...

    def mark_sent(self, delivery_id: UUID, provider_message_id: str | None = None) -> bool: ...

    def schedule_retry(self, delivery_id: UUID, delay_seconds: float, error_code: str) -> bool: ...

    def mark_failed(self, delivery_id: UUID, error_code: str) -> bool: ...


def create_intents(notification: NormalizedNotification, channels: Iterable[str]) -> list[DeliveryIntent]:
    """Create one intent per authorized channel, rejecting unknown channel names."""

    intents: list[DeliveryIntent] = []
    seen: set[str] = set()
    for channel in channels:
        if channel not in DELIVERY_CHANNELS:
            raise ValueError("delivery channel is not supported")
        if channel in seen:
            continue
        seen.add(channel)
        intents.append(
            DeliveryIntent(
                id=uuid4(),
                notification_id=notification.notification_id,
                recipient_id=notification.recipient_id,
                channel=channel,
                event_type=notification.event_type,
                payload=dict(notification.payload),
                correlation_id=notification.correlation_id,
            )
        )
    return intents


class DeliveryOutboxRepository:
    """PostgreSQL outbox. It stores safe template data, never addresses or URLs."""

    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("NOTIFICATIONS_DATABASE_URL is required")
        self.database_url = database_url

    def enqueue_many(self, intents: Iterable[DeliveryIntent]) -> int:
        import psycopg

        inserted = 0
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                for intent in intents:
                    cursor.execute(
                        """INSERT INTO notification_deliveries
                           (id, notification_id, recipient_id, channel, event_type,
                            payload, correlation_id)
                           VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
                           ON CONFLICT (notification_id, recipient_id, channel) DO NOTHING
                           RETURNING id""",
                        (intent.id, intent.notification_id, intent.recipient_id,
                         intent.channel, intent.event_type, json.dumps(intent.payload),
                         intent.correlation_id),
                    )
                    inserted += cursor.fetchone() is not None
        return inserted

    def claim_due(self, limit: int = 20, lease_seconds: float = 60) -> list[DeliveryIntent]:
        import psycopg
        from psycopg.rows import dict_row

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, (int, float))
            or not math.isfinite(lease_seconds)
            or lease_seconds <= 0
        ):
            raise ValueError("lease_seconds must be positive")
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """WITH due AS (
                           SELECT id FROM notification_deliveries
                           WHERE (status IN ('pending', 'retry_wait') AND next_attempt_at <= now())
                              OR (status = 'processing' AND lease_until <= now())
                           ORDER BY next_attempt_at, created_at
                           LIMIT %s FOR UPDATE SKIP LOCKED
                       )
                       UPDATE notification_deliveries AS delivery
                       SET status = 'processing', attempt_count = delivery.attempt_count + 1,
                           lease_until = now() + make_interval(secs => %s), updated_at = now()
                       FROM due WHERE delivery.id = due.id
                       RETURNING delivery.id, delivery.notification_id, delivery.recipient_id,
                                 delivery.channel, delivery.event_type, delivery.payload,
                                 delivery.correlation_id, delivery.attempt_count,
                                 delivery.next_attempt_at""",
                    (limit, float(lease_seconds)),
                )
                return [DeliveryIntent(**row) for row in cursor.fetchall()]

    def mark_sent(self, delivery_id: UUID, provider_message_id: str | None = None) -> bool:
        import psycopg

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """UPDATE notification_deliveries
                       SET status = 'sent', provider_message_id = %s, lease_until = NULL,
                           last_error_code = NULL, updated_at = now()
                       WHERE id = %s AND status = 'processing'""",
                    (provider_message_id, delivery_id),
                )
                return cursor.rowcount == 1

    def schedule_retry(self, delivery_id: UUID, delay_seconds: float, error_code: str) -> bool:
        import psycopg

        if (
            isinstance(delay_seconds, bool)
            or not isinstance(delay_seconds, (int, float))
            or not math.isfinite(delay_seconds)
            or delay_seconds < 0
        ):
            raise ValueError("delay_seconds must be non-negative")
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """UPDATE notification_deliveries
                       SET status = 'retry_wait', next_attempt_at = now() + make_interval(secs => %s),
                           lease_until = NULL, last_error_code = %s, updated_at = now()
                       WHERE id = %s AND status = 'processing'""",
                    (float(delay_seconds), error_code, delivery_id),
                )
                return cursor.rowcount == 1

    def mark_failed(self, delivery_id: UUID, error_code: str) -> bool:
        import psycopg

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """UPDATE notification_deliveries
                       SET status = 'failed', lease_until = NULL, last_error_code = %s,
                           updated_at = now()
                       WHERE id = %s AND status = 'processing'""",
                    (error_code, delivery_id),
                )
                return cursor.rowcount == 1
