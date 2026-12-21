"""Email delivery of generated report PDFs (US-D9).

The route stores the PDF first and only then asks this boundary to deliver it,
so a delivery failure never invalidates the persisted artifact.

Recipients are never taken from the request: they come from
``REPORTS_EMAIL_DESTINATIONS``, a JSON object that maps an owner UUID to one
email address (``{"<uuid>": "ana@example.com"}``). An owner without an entry is
reported as ``blocked``/``RECIPIENT_UNAVAILABLE``. There is intentionally no
``"*"`` wildcard: a report contains one owner's data and must not be sent to a
shared mailbox.
"""

from __future__ import annotations

import asyncio
import json
import logging
import smtplib
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Protocol
from uuid import UUID

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReportDeliveryOutcome:
    status: str  # sent, blocked, failed, retry_wait
    error_code: str | None = None


class ReportDeliveryPort(Protocol):
    async def deliver_report(
        self, *, owner_id: str, run_id: UUID, pdf: bytes, correlation_id: str
    ) -> ReportDeliveryOutcome:
        """Use an authorized recipient resolver and the common transport policy."""
        ...


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int = 587
    username: str = ""
    password: str = ""
    from_email: str = ""
    from_name: str = "PubTube"
    use_tls: bool = True
    use_ssl: bool = False
    timeout_seconds: float = 10.0

    @property
    def usable(self) -> bool:
        return bool(self.host and self.from_email)


def parse_destinations(raw: str) -> dict[str, str]:
    """Parse ``{"<owner uuid>": "<email>"}``; invalid entries are dropped."""
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.error("REPORTS_EMAIL_DESTINATIONS is not valid JSON; report email disabled")
        return {}
    if not isinstance(data, Mapping):
        logger.error("REPORTS_EMAIL_DESTINATIONS must be a JSON object")
        return {}
    destinations: dict[str, str] = {}
    for owner, email in data.items():
        try:
            key = str(UUID(str(owner).strip()))
        except ValueError:
            continue
        if isinstance(email, str) and "@" in email and "\n" not in email and "\r" not in email:
            destinations[key] = email.strip()
    return destinations


Sender = Callable[[SmtpConfig, EmailMessage], None]


def send_with_smtplib(config: SmtpConfig, message: EmailMessage) -> None:
    context = ssl.create_default_context()
    if config.use_ssl:
        client: smtplib.SMTP = smtplib.SMTP_SSL(
            config.host, config.port, timeout=config.timeout_seconds, context=context
        )
    else:
        client = smtplib.SMTP(config.host, config.port, timeout=config.timeout_seconds)
    with client:
        if config.use_tls and not config.use_ssl:
            client.starttls(context=context)
        if config.username:
            client.login(config.username, config.password)
        client.send_message(message)


class SmtpReportDelivery:
    """Send the report PDF as an attachment to the owner's configured address."""

    def __init__(
        self,
        config: SmtpConfig,
        destinations: Mapping[str, str],
        sender: Sender = send_with_smtplib,
    ) -> None:
        self._config = config
        self._destinations = dict(destinations)
        self._sender = sender

    def build_message(self, recipient: str, run_id: UUID, pdf: bytes, correlation_id: str) -> EmailMessage:
        message = EmailMessage()
        message["Subject"] = "Tu reporte de PubTube"
        message["From"] = formataddr((self._config.from_name, self._config.from_email))
        message["To"] = recipient
        message["Message-ID"] = make_msgid(domain="pubtube.local")
        if correlation_id:
            message["X-Correlation-Id"] = correlation_id
        message.set_content(
            "Hola,\n\nAdjuntamos el reporte de publicaciones generado por PubTube.\n\n"
            f"Identificador del reporte: {run_id}\n"
        )
        message.add_attachment(
            pdf, maintype="application", subtype="pdf", filename=f"pubtube-reporte-{run_id}.pdf"
        )
        return message

    async def deliver_report(
        self, *, owner_id: str, run_id: UUID, pdf: bytes, correlation_id: str
    ) -> ReportDeliveryOutcome:
        if not self._config.usable:
            return ReportDeliveryOutcome("blocked", "EMAIL_NOT_CONFIGURED")
        try:
            owner_key = str(UUID(str(owner_id)))
        except ValueError:
            return ReportDeliveryOutcome("blocked", "RECIPIENT_UNAVAILABLE")
        recipient = self._destinations.get(owner_key)
        if not recipient:
            return ReportDeliveryOutcome("blocked", "RECIPIENT_UNAVAILABLE")
        message = self.build_message(recipient, run_id, pdf, correlation_id)
        try:
            await asyncio.to_thread(self._sender, self._config, message)
        except (smtplib.SMTPException, OSError):
            logger.warning("Report email delivery failed for run %s", run_id)
            return ReportDeliveryOutcome("failed", "SMTP_ERROR")
        return ReportDeliveryOutcome("sent")


def build_delivery(settings) -> SmtpReportDelivery | None:
    """Build the delivery port from settings, or None when email is disabled."""
    if not settings.reports_email_enabled:
        return None
    config = SmtpConfig(
        host=settings.smtp_host,
        port=settings.smtp_port,
        username=settings.smtp_username,
        password=settings.smtp_password,
        from_email=settings.smtp_from_email,
        from_name=settings.smtp_from_name,
        use_tls=settings.smtp_use_tls,
        use_ssl=settings.smtp_use_ssl,
        timeout_seconds=settings.smtp_timeout_seconds,
    )
    return SmtpReportDelivery(config, parse_destinations(settings.reports_email_destinations))
