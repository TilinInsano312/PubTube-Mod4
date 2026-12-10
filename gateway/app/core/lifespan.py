"""Application lifecycle resources for the Gateway."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from ..services.upstreams import UpstreamService
from ..events.runtime import build_event_runtime
from .config import settings


def build_upstream_timeout() -> httpx.Timeout:
    """Build the explicit timeout policy used by upstream requests."""

    return httpx.Timeout(
        connect=settings.upstream_connect_timeout_seconds,
        read=settings.upstream_read_timeout_seconds,
        write=settings.upstream_write_timeout_seconds,
        pool=settings.upstream_pool_timeout_seconds,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create and close shared HTTP resources for the application lifetime."""

    timeout = build_upstream_timeout()
    client = httpx.AsyncClient(timeout=timeout)
    app.state.upstream_service = UpstreamService(
        client=client,
        timeout=timeout,
        config=settings,
        tracer=getattr(
            getattr(app.state, "tracing_runtime", None),
            "tracer",
            None,
        ),
    )
    event_runtime = build_event_runtime(settings)
    app.state.event_runtime = event_runtime
    await event_runtime.start()
    try:
        yield
    finally:
        await event_runtime.stop()
        await client.aclose()
        tracing_runtime = getattr(app.state, "tracing_runtime", None)
        if tracing_runtime is not None:
            tracing_runtime.force_flush()
            tracing_runtime.shutdown()
