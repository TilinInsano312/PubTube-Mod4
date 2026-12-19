"""Resolve opted-in publication notifications from the configured M3 producer."""

import os
from uuid import UUID

from .consumer import EventEnvelope
from .repository import NotificationInput

_TEMPLATES = {
    "publish.scheduled": ("Publicación programada", "Una publicación quedó programada."),
    "publish.completed": ("Publicación completada", "Una publicación terminó correctamente."),
    "publish.failed": ("Publicación fallida", "Una publicación requiere revisión."),
}


async def resolve(event: EventEnvelope) -> NotificationInput | None:
    enabled = {item.strip() for item in os.getenv("NOTIFICATIONS_PUBLICATION_EVENTS", "").split(",")}
    if event.source != "module-3" or event.type not in enabled or event.type not in _TEMPLATES:
        return None
    owner = event.payload.get("ownerId")
    if not isinstance(owner, str):
        return None
    try:
        recipient = UUID(owner)
    except ValueError:
        return None
    subject, body = _TEMPLATES[event.type]
    return NotificationInput(
        event_id=event.id, recipient=recipient, channel="in_app", subject=subject, body=body,
    )
