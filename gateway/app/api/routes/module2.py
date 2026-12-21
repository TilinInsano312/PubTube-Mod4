"""Gateway routes owned by PubTube Module 2."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ..permissions import Permission, require_permission

from ...api.dependencies import get_event_runtime, get_upstream_service
from ...clients.errors import UpstreamError
from ...events.access import require_user_subject
from ...events.contracts import EventEnvelope
from ...events.runtime import EventRuntime
from ...services.upstreams import UpstreamModule, UpstreamService
from .proxy import proxy_request


router = APIRouter(tags=["module2"])


@router.get("/events/health")
async def module2_health(
    request: Request,
    upstream_service: UpstreamService = Depends(get_upstream_service),
) -> Response:
    """Forward a Gateway smoke check to Module 2's health endpoint."""

    return await proxy_request(request, upstream_service, UpstreamModule.MODULE2, "/health")


class HistoryEvent(EventEnvelope):
    """Public envelope without Event Store bookkeeping fields."""

    model_config = ConfigDict(extra="ignore")


class EventHistory(BaseModel):
    correlation_id: UUID = Field(alias="correlationId")
    events: list[HistoryEvent]


_HISTORY_HEADERS = {"Cache-Control": "private, no-store"}


@router.get("/events/{correlation_id}", response_model=EventHistory, dependencies=[Depends(require_permission(Permission.ACTIVITY_READ))])
async def get_events(
    correlation_id: UUID,
    request: Request,
    response: Response,
    upstream_service: UpstreamService = Depends(get_upstream_service),
    runtime: EventRuntime = Depends(get_event_runtime),
) -> EventHistory:
    """Read a trace from M2 and disclose only events owned by the session."""
    user_id = require_user_subject(request)
    policy = runtime.hub.policy
    unavailable = HTTPException(
        status_code=503, detail="Event history unavailable", headers=_HISTORY_HEADERS,
    )
    not_found = HTTPException(
        status_code=404, detail="Event history not found", headers=_HISTORY_HEADERS,
    )
    if not policy.available:
        raise unavailable
    try:
        upstream = await upstream_service.client_for(UpstreamModule.MODULE2).request(
            method="GET",
            path=f"/api/events/{correlation_id}",
            correlation_id=getattr(request.state, "correlation_id", None),
            raise_for_status=False,
        )
        if upstream.status_code == 404:
            raise not_found
        if upstream.status_code != 200:
            raise unavailable
        history = EventHistory.model_validate_json(upstream.content)
        if history.correlation_id != correlation_id or any(
            UUID(event.correlation_id) != correlation_id for event in history.events
        ):
            raise unavailable
    except (UpstreamError, ValueError) as exc:
        raise unavailable from exc

    history.events = sorted(
        (event for event in history.events if policy.allows(user_id, event)),
        key=lambda event: (event.timestamp_datetime, event.id),
    )
    if not history.events:
        raise not_found
    response.headers.update(_HISTORY_HEADERS)
    return history
