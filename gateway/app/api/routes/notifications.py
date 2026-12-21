"""Authenticated Gateway route for the private notification service."""

from datetime import datetime
from typing import Literal
from uuid import UUID

import httpx
from anyio import CancelScope
from fastapi import APIRouter, Depends, Query, Request, Security
from fastapi.responses import Response, StreamingResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel

from ..permissions import Permission, require_permission

from ...clients.errors import UpstreamError
from ...core.config import settings
from ...observability import get_logger
from ...observability.tracing import inject_trace_context
from ...services.upstreams import UpstreamModule, UpstreamService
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
    dependencies=[Depends(require_permission(Permission.NOTIFICATIONS_READ)), Security(bearer)],
)
async def get_notifications(request: Request, unread_only: bool = Query(False, alias="unreadOnly"),
                            limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                            upstream: UpstreamService = Depends(get_upstream_service)):
    """Verify user identity and forward the original token to the private service."""
    return await _forward(request, upstream, "/notifications", {"unreadOnly": str(unread_only).lower(),
                                                                   "limit": str(limit), "offset": str(offset)})


@router.get("/notifications/unread-count", dependencies=[Depends(require_permission(Permission.NOTIFICATIONS_READ)), Security(bearer)])
async def unread_count(request: Request, upstream: UpstreamService = Depends(get_upstream_service)):
    return await _forward(request, upstream, "/notifications/unread-count", {})


@router.get(
    "/notifications/stream", dependencies=[Depends(require_permission(Permission.NOTIFICATIONS_READ)), Security(bearer)], response_class=StreamingResponse,
    openapi_extra={"parameters": [{"name": "Last-Event-ID", "in": "header", "required": False,
                                   "schema": {"type": "string", "format": "uuid"}}]},
    responses={
        200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}},
        400: {"description": "Invalid or unavailable user-scoped cursor"},
        401: {"description": "Invalid or expired user JWT"},
        403: {"description": "User identity required"},
        503: {"description": "Stream disabled or unavailable"},
    },
)
async def stream_notifications(request: Request):
    """Relay the private notification stream without buffering it in Gateway."""
    claims = request.state.jwt_claims
    try:
        if claims.get("kind") != "user":
            raise ValueError("user required")
        UUID(claims["sub"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return standard_error(403, "USER_IDENTITY_REQUIRED", "A valid user identity is required")
    headers = {"Authorization": request.headers["authorization"], "Accept": "text/event-stream"}
    if "last-event-id" in request.headers:
        headers["Last-Event-ID"] = request.headers["last-event-id"]
    if correlation_id := getattr(request.state, "correlation_id", None):
        headers["X-Correlation-Id"] = correlation_id
    inject_trace_context(headers)
    # Allow two idle heartbeats while bounding a stalled upstream.
    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=35, write=30, pool=5))
    streaming = False
    try:
        response = await client.send(
            client.build_request("GET", f"{settings.notifications_url.rstrip('/')}/notifications/stream", headers=headers),
            stream=True,
        )
        if response.status_code in (400, 401, 403, 503):
            return Response(content=await response.aread(), status_code=response.status_code,
                            media_type="application/json")
        streaming = (response.status_code == 200 and
                     response.headers.get("content-type", "").split(";")[0] == "text/event-stream")
    except (httpx.HTTPError, ValueError):
        streaming = False
    finally:
        if not streaming:
            with CancelScope(shield=True):
                await client.aclose()
    if not streaming:
        return standard_error(503, "NOTIFICATIONS_UNAVAILABLE", "Notifications are temporarily unavailable")

    async def body():
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        except httpx.HTTPError:
            get_logger().warning("Notification stream interrupted")
        finally:
            with CancelScope(shield=True):
                await response.aclose()
                await client.aclose()

    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/notifications/read-all", dependencies=[Depends(require_permission(Permission.NOTIFICATIONS_MARK_READ)), Security(bearer)])
async def read_all(request: Request, upstream: UpstreamService = Depends(get_upstream_service)):
    return await _forward(request, upstream, "/notifications/read-all", {})


@router.post("/notifications/{notification_id}/read", dependencies=[Depends(require_permission(Permission.NOTIFICATIONS_MARK_READ)), Security(bearer)])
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
    return _response_from_upstream(response, UpstreamModule.NOTIFICATIONS)
