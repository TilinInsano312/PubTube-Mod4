"""Safe message templates for the publication events documented by M3."""

from __future__ import annotations

from collections.abc import Mapping
from html import escape

from .delivery import NotificationMessage
from .recipients import AuthorizedDeliveryIdentity, AuthorizedRecipient


class UnsupportedNotificationEvent(ValueError):
    """Raised when no approved user-facing template exists for an event type."""


class InvalidNotificationPayload(ValueError):
    """Raised when a documented event is missing safe template data."""


def _required_text(payload: Mapping[str, object], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str):
        raise InvalidNotificationPayload(f"{name} must be a string")
    value = value.strip()
    if not value or len(value) > 500 or any(ord(char) < 32 for char in value):
        raise InvalidNotificationPayload(f"{name} is empty or invalid")
    return value


def _scheduled(payload: Mapping[str, object]) -> tuple[str, str]:
    content_id = _required_text(payload, "contentId")
    schedule_at = _required_text(payload, "scheduleAt")
    timezone = _required_text(payload, "timezone")
    text = f"La publicación del contenido {content_id} está programada para {schedule_at} ({timezone})."
    return "Publicación programada", text


def _completed(payload: Mapping[str, object]) -> tuple[str, str]:
    content_id = _required_text(payload, "contentId")
    video_id = _required_text(payload, "youtubeVideoId")
    published_at = _required_text(payload, "publishedAt")
    text = f"El contenido {content_id} se publicó en YouTube como {video_id} el {published_at}."
    return "Publicación completada", text


def _failed(payload: Mapping[str, object]) -> tuple[str, str]:
    content_id = _required_text(payload, "contentId")
    error_code = _required_text(payload, "errorCode")
    attempt = payload.get("attempt")
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 0:
        raise InvalidNotificationPayload("attempt must be a non-negative integer")
    # Do not include the provider's free-form reason: it may contain secrets or
    # implementation details. The stable error code is sufficient for triage.
    if attempt == 0:
        text = (
            f"No se pudo iniciar la publicación del contenido {content_id} "
            f"antes de su vencimiento. Código: {error_code}."
        )
        return "Publicación vencida", text

    text = f"No se pudo publicar el contenido {content_id}. Código: {error_code}. Intento: {attempt}."
    return "Error al publicar", text


_TEMPLATES = {
    "publish.scheduled": _scheduled,
    "publish.completed": _completed,
    "publish.failed": _failed,
}


def render_event_notification(
    event_type: str,
    payload: Mapping[str, object],
    recipient: AuthorizedRecipient | AuthorizedDeliveryIdentity,
    *,
    event_id: str,
    correlation_id: str | None = None,
) -> NotificationMessage:
    """Render a provider-neutral message for a documented publication event.

    The caller must resolve ``recipient`` through an authorized source before
    calling this function. Unknown event types fail closed rather than creating
    a generic message from an unreviewed payload.
    """

    if not isinstance(payload, Mapping):
        raise InvalidNotificationPayload("payload must be a mapping")
    if not isinstance(event_id, str) or not event_id.strip() or any(ord(char) < 32 for char in event_id):
        raise InvalidNotificationPayload("event_id must be a non-empty safe string")
    template = _TEMPLATES.get(event_type)
    if template is None:
        raise UnsupportedNotificationEvent(f"no notification template for {event_type!r}")

    subject, text_body = template(payload)
    html_body = f"<p>{escape(text_body, quote=True)}</p>"
    return NotificationMessage(
        recipient=recipient,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        event_id=event_id.strip(),
        correlation_id=correlation_id,
    )
