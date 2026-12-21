"""Permission checks for authenticated Gateway user routes."""

from collections.abc import Callable
from enum import Enum

from fastapi import Request
from starlette.responses import JSONResponse

from ..middleware.jwt_auth import _unauthorized_response


class Permission(str, Enum):
    CONTENT_READ = "content:read"
    CONTENT_WRITE = "content:write"
    PUBLISH_READ = "publish:read"
    PUBLISH_SCHEDULE = "publish:schedule"
    PUBLISH_RETRY = "publish:retry"
    DASHBOARD_READ = "dashboard:read"
    ACTIVITY_READ = "activity:read"
    NOTIFICATIONS_READ = "notifications:read"
    NOTIFICATIONS_MARK_READ = "notifications:mark_read"
    REPORTS_READ = "reports:read"
    REPORTS_MANAGE = "reports:manage"


_VIEWER = frozenset({
    Permission.CONTENT_READ, Permission.PUBLISH_READ, Permission.DASHBOARD_READ,
    Permission.ACTIVITY_READ, Permission.NOTIFICATIONS_READ,
    Permission.NOTIFICATIONS_MARK_READ, Permission.REPORTS_READ,
})
_ROLE_PERMISSIONS = {
    "viewer": _VIEWER,
    "user": _VIEWER | {
        Permission.CONTENT_WRITE, Permission.PUBLISH_SCHEDULE,
        Permission.PUBLISH_RETRY, Permission.REPORTS_MANAGE,
    },
}


class PermissionDenied(Exception):
    """A verified identity lacks a required permission."""


class AuthenticationRequired(Exception):
    """No verified authentication context is available."""


async def permission_denied_response(_: Request, exc: PermissionDenied) -> JSONResponse:
    return JSONResponse(
        status_code=403,
        content={"detail": "Insufficient permissions", "code": "INSUFFICIENT_PERMISSIONS"},
        headers={"X-Error-Origin": "gateway", "Cache-Control": "no-store"},
    )


async def authentication_required_response(_: Request, exc: AuthenticationRequired) -> JSONResponse:
    return _unauthorized_response()


def require_permission(permission: Permission) -> Callable[[Request], None]:
    """Build a FastAPI dependency for one user permission."""
    if not isinstance(permission, Permission):
        raise ValueError("Unknown permission")

    def check(request: Request) -> None:
        claims = getattr(request.state, "jwt_claims", None)
        if not isinstance(claims, dict):
            raise AuthenticationRequired()
        role = claims.get("role")
        if (
            claims.get("kind") != "user"
            or not isinstance(role, str)
            or permission not in _ROLE_PERMISSIONS.get(role, ())
        ):
            raise PermissionDenied()

    return check
