"""Standalone FastAPI entry point for the publication dashboard."""

import httpx
import psycopg
import logging
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response

from .api.router import api_router
from .core.config import settings
from .observability import ObservabilityMiddleware, configure_metrics, configure_tracing
from .projection import PublicationProjection
from .reports_delivery import build_delivery
from .reports_store import ReportStore


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage tracing resources without inventing a publication source for M3."""
    provider = configure_tracing(settings)
    app.state.tracer = provider.get_tracer("pubtube.dashboard")
    if settings.database_url:
        app.state.publication_projection = PublicationProjection(settings.database_url)
        app.state.projection_migrated = False
        try:
            app.state.publication_projection.migrate()
            app.state.projection_migrated = True
        except Exception:
            logging.getLogger(__name__).error(
                "Dashboard projection initialization failed"
            )
    if settings.reports_database_url:
        try:
            await asyncio.to_thread(ReportStore(settings.reports_database_url).migrate)
        except Exception:
            logging.getLogger(__name__).error("Report schema initialization failed")
    scheduler_task = None
    if settings.reports_database_url and settings.reports_scheduler_enabled:

        async def scheduler_loop():
            repository = ReportStore(settings.reports_database_url)
            while True:
                try:
                    claimed = await asyncio.to_thread(
                        repository.claim_due, settings.reports_max_concurrent_jobs
                    )
                    app.state.report_schedule_blocked.inc(len(claimed))
                    await asyncio.to_thread(repository.purge_expired)
                except Exception:
                    logging.getLogger(__name__).error("Report scheduler tick failed")
                await asyncio.sleep(settings.reports_scheduler_interval_seconds)

        scheduler_task = asyncio.create_task(scheduler_loop())
    try:
        yield
    finally:
        if scheduler_task is not None:
            scheduler_task.cancel()
            try:
                await scheduler_task
            except asyncio.CancelledError:
                pass
        provider.shutdown()


def create_app() -> FastAPI:
    """Build an independently runnable dashboard application."""
    app = FastAPI(title="PubTube Dashboard API", version="0.1.0", lifespan=lifespan)
    app.state.tracer = trace.get_tracer("pubtube.dashboard")
    app.state.service_name = settings.otel_service_name
    app.state.report_delivery = build_delivery(settings)
    app.state.environment = settings.environment
    configure_metrics(app)
    app.add_middleware(ObservabilityMiddleware)
    app.include_router(api_router)

    @app.exception_handler(psycopg.Error)
    async def reports_database_error(request: Request, exc: psycopg.Error):
        return Response(
            '{"status":"error","code":"REPORTS_UNAVAILABLE","message":"Report persistence unavailable"}',
            status_code=503,
            media_type="application/json",
        )

    @app.get("/api/health", tags=["health"])
    async def health():
        return {"status": "ok", "service": "dashboard-api"}

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request):
        return Response(
            generate_latest(request.app.state.metrics_registry),
            media_type=CONTENT_TYPE_LATEST,
        )

    @app.get("/ready", include_in_schema=False)
    async def readiness(request: Request):
        projection = getattr(request.app.state, "publication_projection", None)
        if projection is None:
            if not settings.m3_url or not (
                settings.jwt_secret or settings.jwt_secret_file
            ):
                return Response(status_code=503)
            try:
                async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                    health = await client.get(settings.m3_url.rstrip("/") + "/health")
                    health.raise_for_status()
            except httpx.HTTPError:
                return Response(status_code=503)
            return {"status": "ok", "source": "module3"}
        try:
            if not getattr(request.app.state, "projection_migrated", False):
                await asyncio.to_thread(projection.migrate)
                request.app.state.projection_migrated = True
            await asyncio.to_thread(projection.ping)
        except Exception:
            return Response(status_code=503)
        return {"status": "ok", "source": "connected", "synchronization": "per-owner"}

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    uvicorn.run(app, host="127.0.0.1", port=settings.dashboard_port, access_log=False)
