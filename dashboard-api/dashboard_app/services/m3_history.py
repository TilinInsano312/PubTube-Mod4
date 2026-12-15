"""Read M3 history with the caller's JWT and count only verified publications."""

import asyncio
from typing import Literal

import httpx
from pydantic import AwareDatetime, BaseModel, StrictBool

from ..api.dashboard_models import DashboardCounts, DashboardQuery


class Publication(BaseModel):
    publishId: str
    ownerId: str
    state: Literal["pending", "published", "failed", "publishing", "cancelled"]
    scheduleAt: AwareDatetime
    version: int


class HistoryPage(BaseModel):
    items: list[Publication]
    hasMore: StrictBool
    nextCursor: str | None


class InvalidHistory(Exception):
    """Incomplete or untrusted history must never produce partial counts."""


async def read_counts(url: str, authorization: str, subject: str, correlation: str,
                      filters: DashboardQuery, state: str | None) -> DashboardCounts:
    """M3 filters updatedAt, so apply inclusive scheduleAt bounds here."""
    headers = {"Authorization": authorization}
    if correlation:
        headers["X-Correlation-Id"] = correlation
    params = {"limit": "200", "ownerId": subject}
    latest: dict[str, Publication] = {}
    async with asyncio.timeout(20), httpx.AsyncClient(timeout=5, trust_env=False) as client:
        for _ in range(50):
            response = await client.get(url.rstrip("/") + "/api/publish", headers=headers, params=params)
            response.raise_for_status()
            page = HistoryPage.model_validate_json(response.content)
            for item in page.items:
                if item.ownerId != subject or not item.publishId:
                    raise InvalidHistory
                previous = latest.get(item.publishId)
                if previous is None or item.version > previous.version:
                    latest[item.publishId] = item
            if not page.hasMore:
                break
            if not page.nextCursor or page.nextCursor == params.get("cursor") or not page.items:
                raise InvalidHistory
            params["cursor"] = page.nextCursor
        else:
            raise InvalidHistory

    counts = {"scheduled": 0, "published": 0, "failed": 0}
    for item in latest.values():
        if filters.from_ and item.scheduleAt < filters.from_:
            continue
        if filters.to and item.scheduleAt > filters.to:
            continue
        key = "scheduled" if item.state == "pending" else item.state
        if key in counts and (state is None or key == state):
            counts[key] += 1
    return DashboardCounts(**counts)
