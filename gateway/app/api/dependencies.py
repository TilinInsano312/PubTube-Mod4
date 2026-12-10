"""FastAPI dependencies for the Gateway/BFF layer."""

from fastapi import Request

from ..events.runtime import EventRuntime
from ..services.upstreams import UpstreamService


def get_upstream_service(request: Request) -> UpstreamService:
    """Return the upstream service initialized by the application lifespan."""

    return request.app.state.upstream_service


def get_event_runtime(request: Request) -> EventRuntime:
    """Return the event hub/source runtime initialized by the lifespan."""

    return request.app.state.event_runtime
