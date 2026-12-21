"""Gateway routes owned by PubTube Module 3."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ..permissions import Permission, require_permission

from ...api.dependencies import get_upstream_service
from ...services.upstreams import UpstreamModule, UpstreamService
from .proxy import proxy_request, quote_path_segment


router = APIRouter(tags=["module3"])


@router.post("/auth/register", status_code=201)
@router.post("/auth/login")
@router.post("/auth/refresh")
@router.post("/auth/logout", status_code=204)
@router.get("/auth/me")
async def user_auth_proxy(
    request: Request,
    upstream_service: UpstreamService = Depends(get_upstream_service),
) -> Response:
    """Forward user authentication without changing the upstream contract."""
    return await proxy_request(request, upstream_service, UpstreamModule.MODULE3, request.url.path)


@router.post("/auth/token")
async def issue_module3_token(
    request: Request,
    upstream_service: UpstreamService = Depends(get_upstream_service),
) -> Response:
    """Forward client credentials to Module 3's JWT issuer."""

    return await proxy_request(
        request, upstream_service, UpstreamModule.MODULE3, "/api/auth/token"
    )


@router.get("/publish/health")
async def module3_health(
    request: Request,
    upstream_service: UpstreamService = Depends(get_upstream_service),
) -> Response:
    """Forward a Gateway smoke check to Module 3's health endpoint."""

    return await proxy_request(
        request, upstream_service, UpstreamModule.MODULE3, "/health"
    )


@router.post("/publish/schedule", dependencies=[Depends(require_permission(Permission.PUBLISH_SCHEDULE))])
async def schedule_publication(
    request: Request,
    upstream_service: UpstreamService = Depends(get_upstream_service),
) -> Response:
    """Forward publication scheduling to Module 3."""

    return await proxy_request(
        request,
        upstream_service,
        UpstreamModule.MODULE3,
        "/api/publish/schedule",
    )


@router.post("/publish/{publication_id}/now", dependencies=[Depends(require_permission(Permission.PUBLISH_RETRY))])
async def publish_now(
    publication_id: str,
    request: Request,
    upstream_service: UpstreamService = Depends(get_upstream_service),
) -> Response:
    """Forward an immediate publication request to Module 3."""

    path = f"/api/publish/{quote_path_segment(publication_id)}/now"
    return await proxy_request(request, upstream_service, UpstreamModule.MODULE3, path)


@router.get("/publish", dependencies=[Depends(require_permission(Permission.PUBLISH_READ))])
async def publication_history(
    request: Request,
    upstream_service: UpstreamService = Depends(get_upstream_service),
) -> Response:
    """Forward the paginated publication history; M3 limits it to the caller."""

    return await proxy_request(request, upstream_service, UpstreamModule.MODULE3, "/api/publish")


@router.get("/publish/{publication_id}/status", dependencies=[Depends(require_permission(Permission.PUBLISH_READ))])
async def publication_status(
    publication_id: str,
    request: Request,
    upstream_service: UpstreamService = Depends(get_upstream_service),
) -> Response:
    """Forward a publication status query to Module 3."""

    path = f"/api/publish/{quote_path_segment(publication_id)}/status"
    return await proxy_request(request, upstream_service, UpstreamModule.MODULE3, path)
