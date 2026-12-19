"""Normalize the Saga notification command without accepting duplicate ingress."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


class InvalidNotificationCommand(ValueError):
    """Raised when an M2 notification request cannot be safely interpreted."""


class UnsupportedNotificationCommand(InvalidNotificationCommand):
    """Raised when M2 requests an event type not covered by its current contract."""


@dataclass(frozen=True, slots=True)
class NormalizedNotification:
    """Minimal, safe command that can be planned into per-channel deliveries."""

    notification_id: UUID
    recipient_id: UUID
    event_type: str
    payload: dict[str, object]
    correlation_id: str


def normalize_notification_command(envelope: Mapping[str, object]) -> NormalizedNotification:
    """Normalize only M2's Saga command, using its stable ``notificationId``.

    Direct M3 ``publish.*`` events are intentionally not accepted here. M2 also
    binds those to a different queue, so accepting both paths could deliver the
    same completion twice. The current M2 Saga requests notifications only for
    ``publish.completed``.
    """

    try:
        UUID(_required_string(envelope, "id"))
        correlation_id = str(UUID(_required_string(envelope, "correlationId")))
    except (ValueError, TypeError) as exc:
        raise InvalidNotificationCommand("envelope identifiers must be UUIDs") from exc
    version = envelope.get("version")
    if isinstance(version, bool) or version != 1:
        raise InvalidNotificationCommand("only event envelope version 1 is supported")
    source = _required_string(envelope, "source")
    if not source:
        raise InvalidNotificationCommand("source is required")
    timestamp = _required_string(envelope, "timestamp")
    try:
        occurred_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidNotificationCommand("timestamp must be ISO-8601") from exc
    if occurred_at.utcoffset() is None:
        raise InvalidNotificationCommand("timestamp must include a timezone")
    causation_id = envelope.get("causationId")
    if causation_id is not None:
        try:
            UUID(_required_string(envelope, "causationId"))
        except (ValueError, TypeError) as exc:
            raise InvalidNotificationCommand("causationId must be a UUID or null") from exc

    if envelope.get("type") != "m2.notify.requested":
        raise UnsupportedNotificationCommand("only m2.notify.requested is an approved ingress")

    raw = envelope.get("payload")
    if not isinstance(raw, Mapping):
        raise InvalidNotificationCommand("payload must be an object")
    if raw.get("reason") != "publish.completed":
        raise UnsupportedNotificationCommand("M2 currently requests only publish.completed")

    try:
        notification_id = UUID(_required_string(raw, "notificationId"))
        recipient_id = UUID(_required_string(_required_mapping(raw, "publication"), "ownerId"))
    except (ValueError, TypeError) as exc:
        raise InvalidNotificationCommand("notification or owner identity is invalid") from exc

    publication = _required_mapping(raw, "publication")
    payload = {
        "contentId": _safe_text(publication, "contentId"),
        "youtubeVideoId": _safe_text(publication, "youtubeVideoId"),
        "publishedAt": _safe_text(publication, "publishedAt"),
    }
    return NormalizedNotification(
        notification_id=notification_id,
        recipient_id=recipient_id,
        event_type="publish.completed",
        payload=payload,
        correlation_id=correlation_id,
    )


def _required_mapping(value: Mapping[str, object], name: str) -> Mapping[str, object]:
    result = value.get(name)
    if not isinstance(result, Mapping):
        raise InvalidNotificationCommand(f"{name} must be an object")
    return result


def _required_string(value: Mapping[str, object], name: str) -> str:
    result = value.get(name)
    if not isinstance(result, str):
        raise InvalidNotificationCommand(f"{name} must be a string")
    result = result.strip()
    if not result or len(result) > 500 or any(ord(char) < 32 for char in result):
        raise InvalidNotificationCommand(f"{name} is empty or invalid")
    return result


def _safe_text(value: Mapping[str, object], name: str) -> str:
    return _required_string(value, name)
