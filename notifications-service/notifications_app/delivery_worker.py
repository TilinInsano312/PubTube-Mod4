"""Persist and retry independent deliveries using the existing providers."""

import asyncio
import logging

import psycopg
from psycopg.rows import dict_row

from .delivery import (
    DeliveryResult, DeliveryStatus, DeliveryValidationError,
    NotificationDelivery, NotificationMessage,
)
from .recipients import AuthorizedEmailResolver

logger = logging.getLogger(__name__)


def delivery_state(result: DeliveryResult, attempt: int, maximum: int) -> tuple[str, float]:
    if result.succeeded:
        return "sent", 0
    if result.retryable and attempt < maximum:
        delay = min(30 * 2 ** (attempt - 1), 900)
        return "pending", max(delay, result.retry_after_seconds or 0)
    return "failed", 0


class DeliveryWorker:
    def __init__(self, database_url: str, senders: dict[str, NotificationDelivery], recipients: AuthorizedEmailResolver, max_attempts: int = 3):
        self.database_url, self.senders, self.max_attempts = database_url, senders, max_attempts
        self.recipients = recipients

    def deliver_next(self) -> bool:
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            row = connection.execute("""
                SELECT n.*, d.channel AS delivery_channel, d.attempts
                FROM notification_deliveries d JOIN notifications n ON n.id = d.notification_id
                WHERE d.status = 'pending' AND d.next_attempt_at <= now() AND d.channel = ANY(%s)
                ORDER BY d.next_attempt_at, d.notification_id, d.channel
                LIMIT 1 FOR UPDATE OF d SKIP LOCKED
            """, (list(self.senders),)).fetchone()
            if row is None:
                return False
            channel = row["delivery_channel"]
            attempt = row["attempts"] + 1
            result = asyncio.run(self.deliver(row))
            status, delay = delivery_state(result, attempt, self.max_attempts)
            connection.execute("""
                UPDATE notification_deliveries SET status = %s, attempts = %s,
                    next_attempt_at = now() + make_interval(secs => %s)
                WHERE notification_id = %s AND channel = %s
            """, (status, attempt, delay, row["id"], channel))
            return True

    async def deliver(self, row: dict) -> DeliveryResult:
        recipient = await self.recipients.resolve(row["recipient"])
        if recipient is None or recipient.user_id != row["recipient"]:
            return DeliveryResult(DeliveryStatus.REJECTED)
        try:
            message = NotificationMessage(
                recipient=recipient, subject=row["subject"], text_body=row["body"],
                event_id=row["event_id"],
            )
        except DeliveryValidationError:
            return DeliveryResult(DeliveryStatus.REJECTED)
        return await self.senders[row["delivery_channel"]].deliver(message)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                if await asyncio.to_thread(self.deliver_next):
                    continue
            except Exception as exc:
                logger.warning("Notification worker temporarily unavailable", extra={"error_type": type(exc).__name__})
            try:
                await asyncio.wait_for(stop.wait(), timeout=2)
            except TimeoutError:
                pass


