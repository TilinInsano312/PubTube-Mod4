"""External notification delivery backed by the PostgreSQL outbox."""

import asyncio
import json
import logging
import os
import smtplib
import ssl
from collections.abc import Callable
from email.message import EmailMessage
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import psycopg
from psycopg.rows import dict_row

from .repository import Notification

logger = logging.getLogger(__name__)


class DeliveryFailure(RuntimeError):
    def __init__(self, *, retryable: bool):
        self.retryable = retryable


class EmailDelivery:
    def __init__(self, recipients: dict[UUID, str], host: str, port: int, sender: str,
                 username: str = "", password: str = "", *, starttls: bool = True):
        self.recipients = recipients
        self.host, self.port, self.sender = host, port, sender
        self.username, self.password, self.starttls = username, password, starttls

    def __call__(self, notification: Notification) -> None:
        target = self.recipients.get(notification.recipient)
        if not target:
            raise DeliveryFailure(retryable=False)
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = target
        message["Subject"] = "PubTube · " + " ".join(notification.subject.split())
        message["Message-ID"] = f"<{notification.id}@pubtube>"
        message.set_content(notification.body)
        try:
            with smtplib.SMTP(self.host, self.port, timeout=5) as client:
                if self.starttls:
                    client.starttls(context=ssl.create_default_context())
                if self.username:
                    client.login(self.username, self.password)
                client.send_message(message)
        except smtplib.SMTPRecipientsRefused as exc:
            raise DeliveryFailure(retryable=any(400 <= code < 500 for code, _ in exc.recipients.values())) from exc
        except smtplib.SMTPResponseException as exc:
            raise DeliveryFailure(retryable=400 <= exc.smtp_code < 500) from exc
        except (ssl.SSLCertVerificationError, smtplib.SMTPNotSupportedError) as exc:
            raise DeliveryFailure(retryable=False) from exc
        except (OSError, smtplib.SMTPServerDisconnected) as exc:
            raise DeliveryFailure(retryable=True) from exc


class WebhookDelivery:
    def __init__(self, url: str, provider: str):
        parsed = urlsplit(url)
        expected_host = {"slack": "hooks.slack.com", "discord": "discord.com"}.get(provider)
        if not expected_host or parsed.scheme != "https" or parsed.hostname != expected_host:
            raise ValueError("Configure an HTTPS Slack or Discord webhook")
        self.url, self.provider = url, provider

    def __call__(self, notification: Notification) -> None:
        # Only send the configured event summary to a team channel.
        text = f"PubTube · {notification.subject}\n{notification.body}"
        payload = (
            {"text": text[:4000], "mrkdwn": False, "unfurl_links": False, "unfurl_media": False}
            if self.provider == "slack"
            else {"content": text[:2000], "allowed_mentions": {"parse": []}}
        )
        try:
            result = httpx.post(self.url, json=payload, timeout=5, follow_redirects=False)
        except httpx.TransportError as exc:
            raise DeliveryFailure(retryable=True) from exc
        if not result.is_success:
            raise DeliveryFailure(retryable=result.status_code in (408, 429) or result.status_code >= 500)


class DeliveryWorker:
    def __init__(self, database_url: str, senders: dict[str, Callable[[Notification], None]], max_attempts: int = 3):
        self.database_url, self.senders, self.max_attempts = database_url, senders, max_attempts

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
            status = "sent"
            delay = 0
            try:
                self.senders[channel](Notification.model_validate(row))
            except DeliveryFailure as exc:
                status = "pending" if exc.retryable and attempt < self.max_attempts else "failed"
                delay = min(30 * 2 ** (attempt - 1), 900) if status == "pending" else 0
            except Exception as exc:
                logger.error("Unexpected notification delivery error", extra={"error_type": type(exc).__name__})
                status = "failed"
            connection.execute("""
                UPDATE notification_deliveries SET status = %s, attempts = %s,
                    next_attempt_at = now() + make_interval(secs => %s)
                WHERE notification_id = %s AND channel = %s
            """, (status, attempt, delay, row["id"], channel))
            return True

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                if await asyncio.to_thread(self.deliver_next):
                    continue
            except psycopg.Error:
                logger.warning("Notification outbox temporarily unavailable")
            try:
                await asyncio.wait_for(stop.wait(), timeout=2)
            except TimeoutError:
                pass


def delivery_from_environment() -> DeliveryWorker | None:
    senders: dict[str, Callable[[Notification], None]] = {}
    if os.getenv("NOTIFICATIONS_SMTP_HOST"):
        username = os.getenv("NOTIFICATIONS_SMTP_USERNAME", "")
        password = os.getenv("NOTIFICATIONS_SMTP_PASSWORD", "")
        starttls = os.getenv("NOTIFICATIONS_SMTP_STARTTLS", "true").lower() == "true"
        if bool(username) != bool(password) or (username and not starttls):
            raise ValueError("SMTP credentials require STARTTLS")
        recipients = {UUID(key): value for key, value in json.loads(os.environ["NOTIFICATIONS_EMAIL_RECIPIENTS"]).items()}
        senders["email"] = EmailDelivery(
            recipients, os.environ["NOTIFICATIONS_SMTP_HOST"], int(os.getenv("NOTIFICATIONS_SMTP_PORT", "587")),
            os.environ["NOTIFICATIONS_SMTP_FROM"], username, password, starttls=starttls,
        )
    if os.getenv("NOTIFICATIONS_WEBHOOK_URL"):
        senders["webhook"] = WebhookDelivery(os.environ["NOTIFICATIONS_WEBHOOK_URL"], os.environ["NOTIFICATIONS_WEBHOOK_PROVIDER"])
    if not senders:
        return None
    return DeliveryWorker(os.environ["NOTIFICATIONS_DATABASE_URL"], senders)
