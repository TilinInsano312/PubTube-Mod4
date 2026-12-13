"""Fail-closed authorization boundary for private timeline data.

An adapter must establish ownership from an authoritative source. Correlation
IDs and unverified fields in an incoming envelope are not authorization.
"""
from typing import Protocol

from fastapi import HTTPException, Request

from .contracts import EventEnvelope


class EventAccessPolicy(Protocol):
    """Authorize events using a trusted ownership source."""

    @property
    def available(self) -> bool: ...

    def owner_id(self, event: EventEnvelope) -> str | None: ...

    def owner_id_for_user(self, user_id: str) -> str | None: ...

    def allows(self, user_id: str, event: EventEnvelope) -> bool: ...


class UnavailableEventAccessPolicy:
    """Default until a trusted event ownership contract is available."""

    available = False

    def allows(self, user_id: str, event: EventEnvelope) -> bool:
        return False

    def owner_id(self, event: EventEnvelope) -> str | None:
        return None

    def owner_id_for_user(self, user_id: str) -> str | None:
        return None


class ContractOwnerEventAccessPolicy:
    """Resolve ownership only from explicitly trusted, versioned publishers.

    This adapter stays disabled until operators confirm that each configured
    publisher derives ownerId from its authenticated principal. A correlation
    ID or a caller supplied Gateway header is never an owner source.
    """

    def __init__(self, trusted_sources: set[str], *, enabled: bool) -> None:
        self._trusted_sources = frozenset(source.strip() for source in trusted_sources if source.strip())
        self._enabled = enabled and bool(self._trusted_sources)

    @property
    def available(self) -> bool:
        return self._enabled

    def owner_id(self, event: EventEnvelope) -> str | None:
        if not self.available or event.source not in self._trusted_sources:
            return None
        owner = event.payload.get("ownerId")
        if not isinstance(owner, str) or not owner.strip() or len(owner) > 256:
            return None
        if any(ord(character) < 32 or ord(character) == 127 for character in owner):
            return None
        return owner

    def allows(self, user_id: str, event: EventEnvelope) -> bool:
        return bool(user_id) and self.owner_id(event) == user_id

    def owner_id_for_user(self, user_id: str) -> str | None:
        return user_id if self.available and user_id.strip() else None


def require_user_subject(request: Request) -> str:
    """Return the authenticated user's JWT subject, never a service identity."""

    claims = getattr(request.state, "jwt_claims", None)
    if not isinstance(claims, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    if getattr(request.state, "kind", None) != "user":
        raise HTTPException(status_code=403, detail="User credentials required")
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise HTTPException(status_code=401, detail="Authentication required")
    return subject
