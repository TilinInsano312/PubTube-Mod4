"""Authenticated Gateway route for the private notification service."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Security
from fastapi.responses import Response, StreamingResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel

from ...clients.errors import UpstreamError
from ...services.upstreams import UpstreamModule, UpstreamService
from ...core.config import settings
from ..dependencies import get_upstream_service
from ..errors import standard_error
from .proxy import _response_from_upstream

router = APIRouter(tags=["notifications"])
bearer = HTTPBearer(auto_error=False)


class Notification(BaseModel):
    """Public notification fields."""
    id: UUID
    recipient: UUID
    channel: str
    subject: str
    body: str
    read: bool
    created_at: datetime


class NotificationsData(BaseModel):
    """Collection returned by the endpoint."""
    notifications: list[Notification]


class NotificationsResponse(BaseModel):
    """Successful response envelope."""
    status: Literal["ok"] = "ok"
    data: NotificationsData


class ErrorResponse(BaseModel):
    """Standard service error envelope."""
    status: Literal["error"]
    code: str
    message: str


class AuthError(BaseModel):
    """Authentication failure returned by the gateway middleware."""
    detail: str


@router.get(
    "/notifications", response_model=NotificationsResponse,
    responses={401: {"model": AuthError, "description": "Missing or invalid JWT"},
               403: {"model": ErrorResponse, "description": "User identity required"},
               503: {"model": ErrorResponse, "description": "Notifications service unavailable"}},
    dependencies=[Security(bearer)],
)
async def get_notifications(request: Request, unread_only: bool = Query(False, alias="unreadOnly"),
                            limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                            upstream: UpstreamService = Depends(get_upstream_service)):
    """Verify user identity and forward the original token to the private service."""
    return await _forward(request, upstream, "/notifications", {"unreadOnly": str(unread_only).lower(),
                                                                   "limit": str(limit), "offset": str(offset)})


@router.get("/notifications/unread-count", dependencies=[Security(bearer)])
async def unread_count(request: Request, upstream: UpstreamService = Depends(get_upstream_service)):
    return await _forward(request, upstream, "/notifications/unread-count", {})


@router.get("/notifications/stream", dependencies=[Security(bearer)])
async def stream_notifications(request: Request):
    """Relay the private notification stream without buffering it in Gateway."""
    claims = request.state.jwt_claims
    try:
        if claims.get("kind") != "user":
            raise ValueError("user required")
        UUID(claims["sub"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return standard_error(403, "USER_IDENTITY_REQUIRED", "A valid user identity is required")
    import httpx
    headers = {"Authorization": request.headers["authorization"]}
    for name in ("last-event-id", "x-correlation-id", "traceparent"):
        if name in request.headers:
            headers[name] = request.headers[name]
    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=None, write=30, pool=5))
    try:
        response = await client.send(
            client.build_request("GET", f"{settings.notifications_url.rstrip('/')}/notifications/stream", headers=headers),
            stream=True,
        )
    except (httpx.HTTPError, ValueError):
        await client.aclose()
        return standard_error(503, "NOTIFICATIONS_UNAVAILABLE", "Notifications are temporarily unavailable")
    if response.status_code != 200:
        body = await response.aread()
        status = response.status_code
        await response.aclose()
        await client.aclose()
        return Response(content=body, status_code=status, media_type=response.headers.get("content-type", "application/json"))

    async def body():
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        finally:
            await response.aclose()
            await client.aclose()

    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/notifications/read-all", dependencies=[Security(bearer)])
async def read_all(request: Request, upstream: UpstreamService = Depends(get_upstream_service)):
    return await _forward(request, upstream, "/notifications/read-all", {})


@router.post("/notifications/{notification_id}/read", dependencies=[Security(bearer)])
async def read_one(notification_id: UUID, request: Request,
                   upstream: UpstreamService = Depends(get_upstream_service)):
    return await _forward(request, upstream, f"/notifications/{notification_id}/read", {})


async def _forward(request: Request, upstream: UpstreamService, path: str, params: dict):
    claims = request.state.jwt_claims
    try:
        if claims.get("kind") != "user":
            raise ValueError("User token required")
        UUID(claims["sub"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return standard_error(403, "USER_IDENTITY_REQUIRED", "A valid user identity is required")
    try:
        response = await upstream.client_for(UpstreamModule.NOTIFICATIONS).request(
            request.method, path, headers={"Authorization": request.headers["authorization"]},
            params=params,
            correlation_id=getattr(request.state, "correlation_id", None), raise_for_status=False,
        )
    except (UpstreamError, ValueError):
        return standard_error(503, "NOTIFICATIONS_UNAVAILABLE", "Notifications are temporarily unavailable")
    return _response_from_upstream(response)
