"""Narrow integration boundary for an authorized Notifications Service delivery."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class ReportDeliveryOutcome:
    status: str  # sent, blocked, failed, retry_wait
    error_code: str | None = None


class ReportDeliveryPort(Protocol):
    async def deliver_report(
        self, *, owner_id: str, run_id: UUID, pdf: bytes, correlation_id: str
    ) -> ReportDeliveryOutcome:
        """Use an authorized recipient resolver and the common transport policy."""
        ...
