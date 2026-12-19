"""Authorized owner identity and email-recipient resolution boundaries.

The notifications worker must resolve an owner identity and, for email, an
address from a trusted source before delivery. This module deliberately contains
no HTTP or database client for M3; an integration owner supplies the implementation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class AuthorizedDeliveryIdentity:
    """Owner identity authorized for a delivery channel that needs no email."""

    user_id: UUID
    source: str

    def __post_init__(self) -> None:
        if not isinstance(self.user_id, UUID):
            raise TypeError("user_id must be a UUID")
        if not self.source or "\r" in self.source or "\n" in self.source:
            raise ValueError("source must be a non-empty safe value")


@dataclass(frozen=True, slots=True)
class AuthorizedRecipient:
    """An address resolved for a specific user by an authorized source."""

    user_id: UUID
    email: str
    source: str

    def __post_init__(self) -> None:
        if not isinstance(self.user_id, UUID):
            raise TypeError("user_id must be a UUID")
        if not isinstance(self.email, str):
            raise TypeError("email must be a string")
        if not self.source or "\r" in self.source or "\n" in self.source:
            raise ValueError("source must be a non-empty safe value")


class AuthorizedEmailResolver(Protocol):
    """Port used by the worker to resolve a user UUID to an authorized email."""

    async def resolve(
        self,
        user_id: UUID,
        *,
        correlation_id: str | None = None,
    ) -> AuthorizedRecipient | None:
        """Return an authorized recipient or ``None`` when it cannot be resolved."""


class StaticRecipientResolver:
    """In-memory resolver double for adapter and integration tests.

    Production code must replace this with a resolver backed by an agreed,
    authorized source. Unknown UUIDs intentionally return ``None``.
    """

    def __init__(self, recipients: Mapping[UUID, str], *, source: str = "test-double"):
        self._recipients = dict(recipients)
        self._source = source

    async def resolve(
        self,
        user_id: UUID,
        *,
        correlation_id: str | None = None,
    ) -> AuthorizedRecipient | None:
        email = self._recipients.get(user_id)
        if email is None:
            return None
        return AuthorizedRecipient(user_id=user_id, email=email, source=self._source)
