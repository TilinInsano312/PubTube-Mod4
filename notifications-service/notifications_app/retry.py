"""Provider-neutral, deterministic retry decisions for notification delivery."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .delivery import DeliveryResult


@dataclass(frozen=True, slots=True)
class RetryDecision:
    """Decision for one completed delivery attempt (attempts are 1-based)."""

    should_retry: bool
    next_attempt: int | None
    delay_seconds: float | None
    reason: str


@dataclass(frozen=True, slots=True)
class DeliveryRetryPolicy:
    """Retry transient failures with capped exponential backoff.

    A provider's optional ``retry_after_seconds`` is honored when it is a valid
    non-negative finite number, then capped by ``max_delay_seconds``. This
    supports webhook 429 responses without making the SMTP adapter depend on
    webhook-specific fields.
    """

    max_attempts: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0

    def __post_init__(self) -> None:
        if isinstance(self.max_attempts, bool) or not isinstance(self.max_attempts, int) or self.max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        if not self._finite_positive(self.base_delay_seconds):
            raise ValueError("base_delay_seconds must be finite and positive")
        if not self._finite_positive(self.max_delay_seconds):
            raise ValueError("max_delay_seconds must be finite and positive")
        if self.max_delay_seconds < self.base_delay_seconds:
            raise ValueError("max_delay_seconds must be at least base_delay_seconds")

    @staticmethod
    def _finite_positive(value: object) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and value > 0
        )

    def decide(self, result: DeliveryResult, *, attempt: int) -> RetryDecision:
        """Return whether and when a failed attempt should be retried."""

        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
            raise ValueError("attempt must be a positive integer")
        if result.succeeded:
            return RetryDecision(False, None, None, "delivered")
        if not result.retryable:
            return RetryDecision(False, None, None, "not_retryable")
        if attempt >= self.max_attempts:
            return RetryDecision(False, None, None, "attempts_exhausted")

        delay = self.base_delay_seconds
        # Avoid constructing an unbounded power for malformed or old messages.
        # A finite IEEE-754 float needs fewer than 4096 doublings to span its
        # full positive range, so this stays bounded for corrupt counters.
        for _ in range(min(attempt - 1, 4096)):
            delay = min(delay * 2, self.max_delay_seconds)
            if delay >= self.max_delay_seconds:
                break

        retry_after = getattr(result, "retry_after_seconds", None)
        if (
            isinstance(retry_after, (int, float))
            and not isinstance(retry_after, bool)
            and math.isfinite(retry_after)
            and retry_after >= 0
        ):
            delay = max(delay, retry_after)

        delay = min(delay, self.max_delay_seconds)
        return RetryDecision(True, attempt + 1, float(delay), "transient_failure")
