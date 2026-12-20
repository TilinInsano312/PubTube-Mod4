"""Dependency-free asynchronous SMTP notification adapter.

The blocking :mod:`smtplib` call is isolated in ``asyncio.to_thread``. The
adapter opens one connection per attempt, supports STARTTLS and implicit TLS,
and never retries internally. This keeps transport behavior reusable for the
worker's durable delivery and retry policy.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import socket
import smtplib
import ssl
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formataddr, make_msgid
from typing import Any

from .delivery import (
    DeliveryErrorClass,
    DeliveryResult,
    DeliveryStatus,
    DeliveryValidationError,
    NotificationDelivery,
    NotificationMessage,
)
from .email_address import InvalidEmailAddress, validate_email_address
from .recipients import AuthorizedRecipient

logger = logging.getLogger(__name__)


class SMTPConfigurationError(ValueError):
    """A safe, non-secret SMTP configuration error."""

    def __init__(self, field_name: str, reason: str):
        self.field_name = field_name
        self.reason = reason
        super().__init__(f"invalid SMTP configuration field {field_name}: {reason}")


@dataclass(frozen=True, slots=True)
class SMTPConfig:
    """Validated SMTP settings loaded from environment variables."""

    enabled: bool = False
    host: str = ""
    port: int = 587
    username: str = ""
    password: str = field(default="", repr=False)
    from_email: str = ""
    from_name: str = ""
    use_tls: bool = True
    use_ssl: bool = False
    timeout_seconds: float = 10.0

    def __post_init__(self) -> None:
        self.validate()

    @classmethod
    def disabled(cls) -> "SMTPConfig":
        """Return the safe default used when SMTP has no valid configuration."""

        return cls(enabled=False, use_tls=False)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "SMTPConfig":
        """Build and validate settings from the documented ``SMTP_*`` names."""

        env = os.environ if environ is None else environ
        return cls(
            enabled=_parse_bool(env, "SMTP_ENABLED", default=False),
            host=env.get("SMTP_HOST", ""),
            port=_parse_int(env, "SMTP_PORT", default=587),
            username=env.get("SMTP_USERNAME", ""),
            password=env.get("SMTP_PASSWORD", ""),
            from_email=env.get("SMTP_FROM_EMAIL", ""),
            from_name=env.get("SMTP_FROM_NAME", ""),
            use_tls=_parse_bool(env, "SMTP_USE_TLS", default=True),
            use_ssl=_parse_bool(env, "SMTP_USE_SSL", default=False),
            timeout_seconds=_parse_float(env, "SMTP_TIMEOUT_SECONDS", default=10.0),
        )

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> "SMTPConfig":
        """Alias that reads naturally at application composition sites."""

        return cls.from_env(environ)

    def validate(self) -> None:
        if not isinstance(self.enabled, bool):
            raise SMTPConfigurationError("SMTP_ENABLED", "must be true or false")
        if not isinstance(self.port, int) or isinstance(self.port, bool) or not 1 <= self.port <= 65535:
            raise SMTPConfigurationError("SMTP_PORT", "must be between 1 and 65535")
        if not isinstance(self.timeout_seconds, (int, float)) or not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise SMTPConfigurationError("SMTP_TIMEOUT_SECONDS", "must be a finite positive number")
        if self.use_tls and self.use_ssl:
            raise SMTPConfigurationError("SMTP_USE_TLS/SMTP_USE_SSL", "cannot both be true")
        if any(char in self.host for char in "\r\n\t "):
            raise SMTPConfigurationError("SMTP_HOST", "must not contain whitespace")
        if any(char in self.username for char in "\r\n") or any(char in self.password for char in "\r\n"):
            raise SMTPConfigurationError("SMTP_USERNAME/SMTP_PASSWORD", "must not contain line breaks")
        if any(char in self.from_name for char in "\r\n"):
            raise SMTPConfigurationError("SMTP_FROM_NAME", "must not contain line breaks")
        if self.username and not self.password:
            raise SMTPConfigurationError("SMTP_PASSWORD", "is required when SMTP_USERNAME is set")
        if self.password and not self.username:
            raise SMTPConfigurationError("SMTP_USERNAME", "is required when SMTP_PASSWORD is set")
        if self.from_email:
            try:
                validate_email_address(self.from_email, field_name="SMTP_FROM_EMAIL")
            except InvalidEmailAddress as exc:
                raise SMTPConfigurationError("SMTP_FROM_EMAIL", "must be a valid email address") from exc
        if self.enabled:
            if not self.host:
                raise SMTPConfigurationError("SMTP_HOST", "is required when SMTP_ENABLED is true")
            if not self.from_email:
                raise SMTPConfigurationError("SMTP_FROM_EMAIL", "is required when SMTP_ENABLED is true")


@dataclass(frozen=True, slots=True)
class _SMTPFailure:
    error_class: DeliveryErrorClass
    error_code: str
    smtp_code: int | None = None


SMTPFactory = Callable[..., Any]


class SMTPProvider(NotificationDelivery):
    """SMTP implementation of the shared notification delivery port."""

    provider_name = "smtp"

    def __init__(
        self,
        config: SMTPConfig,
        *,
        smtp_factory: SMTPFactory = smtplib.SMTP,
        smtp_ssl_factory: SMTPFactory = smtplib.SMTP_SSL,
        configuration_error: SMTPConfigurationError | None = None,
        log: logging.Logger | None = None,
    ):
        config.validate()
        self.config = config
        self._smtp_factory = smtp_factory
        self._smtp_ssl_factory = smtp_ssl_factory
        self._configuration_error = configuration_error
        self._logger = log or logger

    @classmethod
    def from_environment(
        cls,
        environ: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> "SMTPProvider":
        """Create a provider without making invalid SMTP config fatal at startup."""

        try:
            config = SMTPConfig.from_env(environ)
        except SMTPConfigurationError as exc:
            provider = cls(SMTPConfig.disabled(), configuration_error=exc, **kwargs)
            provider._log(
                logging.WARNING,
                "SMTP provider disabled because configuration is invalid",
                correlation_id=None,
                status=DeliveryStatus.DISABLED,
                error_class=DeliveryErrorClass.CONFIGURATION,
                error_code="smtp_configuration_invalid",
            )
            return provider
        return cls(config, **kwargs)

    @property
    def enabled(self) -> bool:
        """Whether a valid SMTP connection can be attempted."""

        return self.config.enabled and self._configuration_error is None

    async def deliver(self, message: NotificationMessage) -> DeliveryResult:
        """Attempt one message delivery without blocking the event loop."""

        correlation_id = message.correlation_id
        if not isinstance(message.recipient, AuthorizedRecipient):
            result = DeliveryResult(
                status=DeliveryStatus.REJECTED,
                correlation_id=correlation_id,
                error_class=DeliveryErrorClass.UNAUTHORIZED,
                error_code="email_recipient_not_authorized",
            )
            self._log_result("SMTP delivery rejected", result)
            return result
        try:
            recipient_email = validate_email_address(message.recipient.email, field_name="recipient")
        except InvalidEmailAddress:
            result = DeliveryResult(
                status=DeliveryStatus.REJECTED,
                correlation_id=correlation_id,
                error_class=DeliveryErrorClass.INVALID_RECIPIENT,
                error_code="recipient_invalid",
            )
            self._log_result("SMTP delivery rejected", result)
            return result

        if self._configuration_error is not None:
            result = DeliveryResult(
                status=DeliveryStatus.FAILED,
                correlation_id=correlation_id,
                error_class=DeliveryErrorClass.CONFIGURATION,
                error_code="smtp_configuration_invalid",
            )
            self._log_result("SMTP delivery unavailable", result)
            return result
        if not self.config.enabled:
            result = DeliveryResult(
                status=DeliveryStatus.DISABLED,
                correlation_id=correlation_id,
                error_code="smtp_disabled",
            )
            self._log_result("SMTP delivery skipped", result)
            return result

        return await asyncio.to_thread(self._deliver_blocking, message, recipient_email)

    async def send(
        self,
        *,
        recipient: AuthorizedRecipient | object,
        subject: str,
        text_body: str | None = None,
        html_body: str | None = None,
        attachments: Sequence[Any] = (),
        correlation_id: str | None = None,
        event_id: str | None = None,
    ) -> DeliveryResult:
        """Convenience method that refuses unresolved or unauthorized addresses."""

        if not isinstance(recipient, AuthorizedRecipient):
            result = DeliveryResult(
                status=DeliveryStatus.REJECTED,
                correlation_id=correlation_id,
                error_class=DeliveryErrorClass.UNAUTHORIZED,
                error_code="recipient_not_authorized",
            )
            self._log_result("SMTP delivery rejected", result)
            return result
        try:
            message = NotificationMessage(
                recipient=recipient,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                attachments=attachments,
                correlation_id=correlation_id,
                event_id=event_id,
            )
        except DeliveryValidationError:
            result = DeliveryResult(
                status=DeliveryStatus.REJECTED,
                correlation_id=correlation_id,
                error_class=DeliveryErrorClass.INVALID_MESSAGE,
                error_code="message_invalid",
            )
            self._log_result("SMTP delivery rejected", result)
            return result
        return await self.deliver(message)

    def _deliver_blocking(self, message: NotificationMessage, recipient_email: str) -> DeliveryResult:
        email_message = self._build_message(message, recipient_email)
        client = None
        sent = False
        try:
            client = self._open_client()
            if self.config.use_tls:
                client.starttls(context=ssl.create_default_context())
            if self.config.username:
                client.login(self.config.username, self.config.password)
            client.send_message(email_message)
            sent = True
            result = DeliveryResult(
                status=DeliveryStatus.SENT,
                correlation_id=message.correlation_id,
                provider_message_id=email_message.get("Message-ID"),
            )
            self._log_result("SMTP delivery accepted", result)
            return result
        except Exception as exc:  # smtplib exposes several unrelated exception classes.
            failure = _classify_smtp_error(exc)
            result = DeliveryResult(
                status=DeliveryStatus.FAILED,
                correlation_id=message.correlation_id,
                error_class=failure.error_class,
                error_code=failure.error_code,
                smtp_code=failure.smtp_code,
            )
            self._log_result("SMTP delivery failed", result, error_type=type(exc).__name__)
            return result
        finally:
            if client is not None:
                self._close_client(client, sent=sent)

    def _open_client(self) -> Any:
        factory = self._smtp_ssl_factory if self.config.use_ssl else self._smtp_factory
        kwargs: dict[str, Any] = {"timeout": self.config.timeout_seconds}
        if self.config.use_ssl:
            kwargs["context"] = ssl.create_default_context()
        return factory(self.config.host, self.config.port, **kwargs)

    @staticmethod
    def _close_client(client: Any, *, sent: bool) -> None:
        try:
            client.quit()
        except Exception:
            # A failed QUIT after DATA does not undo an accepted message.
            if not sent:
                try:
                    client.close()
                except Exception:
                    pass

    def _build_message(self, message: NotificationMessage, recipient_email: str) -> EmailMessage:
        email_message = EmailMessage(policy=SMTP_POLICY)
        sender = formataddr((self.config.from_name, self.config.from_email)) if self.config.from_name else self.config.from_email
        email_message["From"] = sender
        email_message["To"] = recipient_email
        email_message["Subject"] = message.subject
        email_message["Message-ID"] = make_msgid()

        plain_text = message.text_body if message.text_body is not None else "This message is best viewed as HTML."
        email_message.set_content(plain_text)
        if message.html_body is not None:
            email_message.add_alternative(message.html_body, subtype="html")
        for attachment in message.attachments:
            maintype, subtype = attachment.content_type.split("/", 1)
            email_message.add_attachment(
                attachment.content,
                maintype=maintype,
                subtype=subtype,
                filename=attachment.filename,
            )
        return email_message

    def _log_result(
        self,
        text: str,
        result: DeliveryResult,
        *,
        error_type: str | None = None,
    ) -> None:
        extra = {
            "provider": self.provider_name,
            "correlationId": result.correlation_id,
            "deliveryStatus": result.status.value,
            "retryable": result.retryable,
            "errorClass": result.error_class.value if result.error_class else None,
            "errorCode": result.error_code,
            "smtpCode": result.smtp_code,
        }
        if error_type:
            extra["errorType"] = error_type
        level = logging.INFO if result.succeeded or result.status is DeliveryStatus.DISABLED else logging.WARNING
        self._logger.log(level, text, extra=extra)

    def _log(
        self,
        level: int,
        text: str,
        *,
        correlation_id: str | None,
        status: DeliveryStatus,
        error_class: DeliveryErrorClass | None,
        error_code: str | None,
    ) -> None:
        self._logger.log(
            level,
            text,
            extra={
                "provider": self.provider_name,
                "correlationId": correlation_id,
                "deliveryStatus": status.value,
                "retryable": error_class is DeliveryErrorClass.TRANSIENT,
                "errorClass": error_class.value if error_class else None,
                "errorCode": error_code,
            },
        )


def _classify_smtp_error(exc: Exception) -> _SMTPFailure:
    """Map a transport exception to the result contract without its message."""

    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return _SMTPFailure(DeliveryErrorClass.AUTHENTICATION, "smtp_authentication_failed", _smtp_code(exc))
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [code for code in (_smtp_code(value) for value in exc.recipients.values()) if code is not None]
        code = codes[0] if codes else None
        if codes and all(400 <= item < 500 for item in codes):
            return _SMTPFailure(DeliveryErrorClass.TRANSIENT, "smtp_recipient_transient", code)
        return _SMTPFailure(DeliveryErrorClass.PERMANENT, "smtp_recipient_rejected", code)
    if isinstance(exc, smtplib.SMTPResponseException):
        code = _smtp_code(exc)
        if code is not None and 400 <= code < 500:
            return _SMTPFailure(DeliveryErrorClass.TRANSIENT, "smtp_transient_failure", code)
        return _SMTPFailure(DeliveryErrorClass.PERMANENT, "smtp_permanent_failure", code)
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionError, smtplib.SMTPServerDisconnected)):
        return _SMTPFailure(DeliveryErrorClass.TRANSIENT, "smtp_connection_transient")
    if isinstance(exc, OSError):
        return _SMTPFailure(DeliveryErrorClass.TRANSIENT, "smtp_connection_transient")
    if isinstance(exc, smtplib.SMTPException):
        return _SMTPFailure(DeliveryErrorClass.PERMANENT, "smtp_permanent_failure")
    return _SMTPFailure(DeliveryErrorClass.PERMANENT, "smtp_delivery_failed")


def _smtp_code(value: object) -> int | None:
    if isinstance(value, tuple) and value and isinstance(value[0], int):
        return value[0]
    code = getattr(value, "smtp_code", None)
    return code if isinstance(code, int) else None


def _parse_bool(env: Mapping[str, str], name: str, *, default: bool) -> bool:
    value = env.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise SMTPConfigurationError(name, "must be true or false")


def _parse_int(env: Mapping[str, str], name: str, *, default: int) -> int:
    value = env.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise SMTPConfigurationError(name, "must be an integer") from exc


def _parse_float(env: Mapping[str, str], name: str, *, default: float) -> float:
    value = env.get(name)
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise SMTPConfigurationError(name, "must be a number") from exc
