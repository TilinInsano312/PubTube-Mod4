"""Production recipient resolver based on the publication owner (ownerId).

M3 derives ``payload.ownerId`` from the authenticated principal that scheduled
the publication (issue #24 of DPMod3-2026); it never comes from the client.
M2 copies that payload unchanged into ``m2.notify.requested.payload.publication``
(ADR-0005 of PubTube-Modulo2). The owner is trusted only when the envelope
``source`` is in ``NOTIFICATIONS_TRUSTED_SOURCES`` (default ``module-2,module-3``).

Enable it with ``NOTIFICATIONS_RECIPIENT_RESOLVER=notifications_app.owner_resolver:resolve``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from .consumer import EventEnvelope
from .recipients import AuthorizedDeliveryIdentity
from .repository import NotificationInput
from .templates import InvalidNotificationPayload, UnsupportedNotificationEvent, render_event_notification

NOTIFY_REQUESTED = "m2.notify.requested"
PUBLICATION_TYPES = frozenset({"publish.scheduled", "publish.completed", "publish.failed"})
CHANNEL = "in-app"


def trusted_sources() -> frozenset[str]:
    raw = os.getenv("NOTIFICATIONS_TRUSTED_SOURCES", "module-2,module-3")
    return frozenset(value.strip() for value in raw.split(",") if value.strip())


def publication_type(event_type: str) -> str:
    """Accept both ``publish.completed`` (M3 type) and ``m3.publish.completed`` (routing key)."""
    return event_type[3:] if event_type.startswith("m3.") else event_type


def fact_id(correlation_id: str, content_id: str, kind: str, attempt: Any = None) -> str:
    """Stable identifier of the fact, shared by the M3 event and M2's request.

    For ``publish.completed`` it equals M2's ``notificationId``
    (uuid5(NAMESPACE_URL, "<correlationId>:<contentId>:publish.completed")), so
    the same publication never produces two notifications.
    """
    suffix = f":{attempt}" if kind == "publish.failed" else ""
    return str(uuid5(NAMESPACE_URL, f"{correlation_id}:{content_id}:{kind}{suffix}"))


def _owner(payload: Mapping[str, Any]) -> UUID | None:
    owner = payload.get("ownerId")
    if not isinstance(owner, str):
        return None
    try:
        return UUID(owner.strip())
    except ValueError:
        # Service principals (client_id) are not users and have no inbox.
        return None


def _extract(event: EventEnvelope) -> tuple[str, Mapping[str, Any], str] | None:
    """Return (publication type, publication payload, fact id) or None."""
    if event.type == NOTIFY_REQUESTED:
        publication = event.payload.get("publication")
        reason = event.payload.get("reason", "publish.completed")
        notification_id = event.payload.get("notificationId")
        if not isinstance(publication, Mapping) or reason not in PUBLICATION_TYPES:
            return None
        if not isinstance(notification_id, str) or not notification_id.strip():
            return None
        return reason, publication, notification_id.strip()
    kind = publication_type(event.type)
    if kind not in PUBLICATION_TYPES:
        return None
    content_id = event.payload.get("contentId")
    if not isinstance(content_id, str) or not content_id.strip():
        return None
    return kind, event.payload, fact_id(event.correlationId, content_id.strip(), kind, event.payload.get("attempt"))


async def resolve(event: EventEnvelope) -> NotificationInput | None:
    if event.source not in trusted_sources():
        return None
    extracted = _extract(event)
    if extracted is None:
        return None
    kind, publication, event_id = extracted
    owner = _owner(publication)
    if owner is None:
        return None
    try:
        message = render_event_notification(
            kind, publication, AuthorizedDeliveryIdentity(user_id=owner, source=event.source),
            event_id=event_id, correlation_id=event.correlationId,
        )
    except (InvalidNotificationPayload, UnsupportedNotificationEvent):
        return None
    return NotificationInput(
        event_id=event_id, recipient=owner, channel=CHANNEL,
        subject=message.subject, body=message.text_body or "",
    )
