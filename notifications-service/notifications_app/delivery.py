"""Common notification-delivery port and value objects.

SMTP and webhook adapters implement the same asynchronous port. The
port returns one result per attempt; retry and durable idempotency policies stay
in the notification worker, not in the transport adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol, Sequence, runtime_checkable

from .recipients import AuthorizedDeliveryIdentity, AuthorizedRecipient


class DeliveryValidationError(ValueError):
    """Raised when a delivery message is not safe to construct."""


@dataclass(frozen=True, slots=True)
class EmailAttachment:
    """Binary attachment metadata suitable for an email MIME part."""

    filename: str
    content: bytes
    content_type: str = "application/octet-stream"

    def __post_init__(self) -> None:
        if not self.filename or "\r" in self.filename or "\n" in self.filename:
            raise DeliveryValidationError("attachment filename is invalid")
        if "/" in self.filename or "\\" in self.filename:
            raise DeliveryValidationError("attachment filename must be a basename")
        if not isinstance(self.content, (bytes, bytearray, memoryview)):
            raise DeliveryValidationError("attachment content must be bytes")
        if not self.content_type or "/" not in self.content_type:
            raise DeliveryValidationError("attachment content type is invalid")
        maintype, subtype = self.content_type.split("/", 1)
        if not maintype or not subtype or any(char.isspace() for char in self.content_type):
            raise DeliveryValidationError("attachment content type is invalid")
        object.__setattr__(self, "content", bytes(self.content))


@dataclass(frozen=True, slots=True)
class NotificationMessage:
    """A fully authorized message ready for a delivery adapter."""

    recipient: AuthorizedRecipient | AuthorizedDeliveryIdentity
    subject: str
    text_body: str | None = None
    html_body: str | None = None
    attachments: Sequence[EmailAttachment] = field(default_factory=tuple)
    correlation_id: str | None = None
    event_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.recipient, (AuthorizedRecipient, AuthorizedDeliveryIdentity)):
            raise DeliveryValidationError("recipient identity must be resolved and authorized")
        if not isinstance(self.subject, str) or not self.subject.strip():
            raise DeliveryValidationError("subject must not be empty")
        if "\r" in self.subject or "\n" in self.subject:
            raise DeliveryValidationError("subject contains forbidden header characters")
        if self.text_body is None and self.html_body is None:
            raise DeliveryValidationError("text_body or html_body is required")
        if self.text_body is not None and not isinstance(self.text_body, str):
            raise DeliveryValidationError("text_body must be a string")
        if self.html_body is not None and not isinstance(self.html_body, str):
            raise DeliveryValidationError("html_body must be a string")
        normalized_attachments = tuple(self.attachments)
        if not all(isinstance(item, EmailAttachment) for item in normalized_attachments):
            raise DeliveryValidationError("attachments must contain EmailAttachment values")
        object.__setattr__(self, "attachments", normalized_attachments)


class DeliveryStatus(str, Enum):
    """Transport outcome, independent from retry classification."""

    SENT = "sent"
    DISABLED = "disabled"
    FAILED = "failed"
    REJECTED = "rejected"


class DeliveryErrorClass(str, Enum):
    """Stable classification consumed by a future retry policy."""

    TRANSIENT = "transient"
    PERMANENT = "permanent"
    CONFIGURATION = "configuration"
    AUTHENTICATION = "authentication"
    INVALID_RECIPIENT = "invalid_recipient"
    UNAUTHORIZED = "unauthorized"
    INVALID_MESSAGE = "invalid_message"


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """Safe result of exactly one provider attempt."""

    status: DeliveryStatus
    correlation_id: str | None = None
    error_class: DeliveryErrorClass | None = None
    error_code: str | None = None
    smtp_code: int | None = None
    retry_after_seconds: float | None = None
    provider_message_id: str | None = None

    @property
    def succeeded(self) -> bool:
        """Whether the provider accepted the message for delivery."""

        return self.status is DeliveryStatus.SENT

    @property
    def retryable(self) -> bool:
        """Whether a caller may classify this result as a transient failure."""

        return self.error_class is DeliveryErrorClass.TRANSIENT

    @property
    def permanent(self) -> bool:
        """Whether another attempt is not expected to fix this result."""

        return self.error_class in {
            DeliveryErrorClass.PERMANENT,
            DeliveryErrorClass.CONFIGURATION,
            DeliveryErrorClass.AUTHENTICATION,
            DeliveryErrorClass.INVALID_RECIPIENT,
            DeliveryErrorClass.UNAUTHORIZED,
            DeliveryErrorClass.INVALID_MESSAGE,
        }


@runtime_checkable
class NotificationDelivery(Protocol):
    """Asynchronous delivery port shared by SMTP and future webhooks."""

    async def deliver(self, message: NotificationMessage) -> DeliveryResult:
        """Attempt one delivery without applying a retry policy."""

        ...
