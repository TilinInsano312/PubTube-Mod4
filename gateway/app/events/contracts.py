"""Versioned event contracts shared by the timeline transport and sources."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EventEnvelope(BaseModel):
    """Canonical PubTube event envelope.

    The model deliberately allows additional fields so the Gateway can relay
    newer envelope metadata without silently dropping it. The fields owned by
    Module 4 are validated and serialized with the camelCase contract used by
    the other modules.
    """

    model_config = ConfigDict(
        extra="allow",
        populate_by_name=True,
    )

    id: str = Field(min_length=1, max_length=256)
    type: str = Field(min_length=1, max_length=200)
    version: int = Field(default=1, ge=1)
    timestamp: str = Field(min_length=1, max_length=80)
    correlation_id: str = Field(
        alias="correlationId",
        min_length=1,
        max_length=256,
    )
    causation_id: str | None = Field(
        default=None,
        alias="causationId",
        max_length=256,
    )
    source: str = Field(min_length=1, max_length=200)
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("id", "type", "correlation_id", "source")
    @classmethod
    def validate_text_identifier(cls, value: str) -> str:
        """Reject empty/control values that could corrupt an SSE frame."""

        if not value.strip():
            raise ValueError("value must not be blank")
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("value contains a control character")
        return value

    @field_validator("timestamp")
    @classmethod
    def validate_timestamp(cls, value: str) -> str:
        """Validate an ISO-8601 timestamp while preserving its source text."""

        if not value.strip():
            raise ValueError("timestamp must not be blank")
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("timestamp must be ISO-8601") from exc
        return value

    @field_validator("causation_id")
    @classmethod
    def validate_optional_causation_id(cls, value: str | None) -> str | None:
        """Treat an empty optional causation ID as absent."""

        if value is None:
            return None
        if not value.strip():
            return None
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("causationId contains a control character")
        return value

    @property
    def timestamp_datetime(self) -> datetime:
        """Return the event timestamp as an aware UTC-compatible datetime."""

        parsed = datetime.fromisoformat(self.timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed
