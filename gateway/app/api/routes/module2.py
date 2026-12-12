"""Gateway routes owned by PubTube Module 2."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from ...api.dependencies import get_upstream_service
from ...events.access import require_user_subject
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


@router.get("/events/{correlation_id}")
async def get_events(
    correlation_id: str,
    request: Request,
    upstream_service: UpstreamService = Depends(get_upstream_service),
) -> Response:
    """Deny history until an authoritative ownership check is available."""

    require_user_subject(request)
    raise HTTPException(status_code=503, detail="Event history authorization unavailable")
