"""Boundary for a future authenticated, complete M3 publication snapshot.

No production implementation exists until M3 provides identity, version, and
snapshot consistency semantics. Never mark an owner ready using partial pages.
"""
from dataclasses import dataclass
from typing import Protocol

from .projection import PublicationEvent


@dataclass(frozen=True)
class PublicationSnapshot:
    owner_id: str
    events: tuple[PublicationEvent, ...]
    watermark: str


class AuthorizedSnapshotSource(Protocol):
    async def fetch_complete_snapshot(self, owner_id: str) -> PublicationSnapshot:
        """Return a complete owner-authorized snapshot and a stable watermark."""
        ...


class SnapshotUnavailable(RuntimeError):
    """The agreed authoritative external source is not available yet."""


class UnavailableSnapshotSource:
    async def fetch_complete_snapshot(self, owner_id: str) -> PublicationSnapshot:
        raise SnapshotUnavailable("M3 has not provided an authorized snapshot contract")
