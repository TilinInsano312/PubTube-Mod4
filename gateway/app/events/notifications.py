"""Internal notifications derived from events accepted by the Gateway."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from .contracts import EventEnvelope


NOTIFICATION_TOPICS = ("notify.*", "publish.*")
_NOTIFICATION_PREFIXES = frozenset(topic[:-2] for topic in NOTIFICATION_TOPICS)


class Notification(BaseModel):
    """Metadata shared by future notification delivery channels."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    event_id: str = Field(alias="eventId")
    event_type: str = Field(alias="eventType")
    correlation_id: str = Field(alias="correlationId")
    timestamp: datetime
    source: str


class NotificationSubscriber:
    """Collect notifications once per event ID for one Gateway runtime."""

    def __init__(self) -> None:
        self._notifications: dict[str, Notification] = {}

    def accept(self, event: EventEnvelope) -> Notification | None:
        """Return the new notification, if the event matches a trigger."""

        prefix, _, name = event.type.partition(".")
        if prefix not in _NOTIFICATION_PREFIXES or not name.strip() or "." in name:
            return None
        if event.id in self._notifications:
            return None

        notification = Notification(
            event_id=event.id,
            event_type=event.type,
            correlation_id=event.correlation_id,
            timestamp=event.timestamp_datetime,
            source=event.source,
        )
        self._notifications[event.id] = notification
        return notification

    def snapshot(self) -> tuple[Notification, ...]:
        """Return notifications in acceptance order."""

        return tuple(self._notifications.values())
