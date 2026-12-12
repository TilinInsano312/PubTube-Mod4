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

    def allows(self, user_id: str, event: EventEnvelope) -> bool: ...


class UnavailableEventAccessPolicy:
    """Default until a trusted event ownership contract is available."""

    available = False

    def allows(self, user_id: str, event: EventEnvelope) -> bool:
        return False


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
