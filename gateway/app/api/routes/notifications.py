"""Authenticated notification query."""

from typing import Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Query, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel
from fastapi import Security

from ...core.config import settings
from ...notifications.repository import Notification, NotificationRepository
from ..errors import standard_error

router = APIRouter(tags=["notifications"])
bearer = HTTPBearer(auto_error=False)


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
               503: {"model": ErrorResponse, "description": "Notification database unavailable"}},
    dependencies=[Security(bearer)],
)
def get_notifications(request: Request, unread_only: bool = Query(False, alias="unreadOnly")):
    """List notifications for the verified user subject, never a client-provided ID."""
    claims = request.state.jwt_claims
    try:
        if claims.get("kind") != "user":
            raise ValueError("User token required")
        recipient = UUID(claims["sub"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return standard_error(403, "USER_IDENTITY_REQUIRED", "A valid user identity is required")
    if not settings.notifications_database_url:
        return standard_error(503, "NOTIFICATIONS_UNAVAILABLE", "Notifications are temporarily unavailable")
    try:
        notifications = NotificationRepository(settings.notifications_database_url).list_for_recipient(recipient, unread_only)
    except psycopg.Error:
        return standard_error(503, "NOTIFICATIONS_UNAVAILABLE", "Notifications are temporarily unavailable")
    return NotificationsResponse(data=NotificationsData(notifications=notifications))
