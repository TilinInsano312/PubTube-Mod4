"""Owner-scoped PDF export and persistent report scheduling endpoints."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4

import httpx
import jwt
import psycopg
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, ValidationError

from ...core.config import settings
from ...projection import ProjectionNotReady
from ...reports_pdf import render_report
from ...reports_store import ReportStore, ScheduleInput
from ...services.m3_history import InvalidHistory, read_counts
from ..dashboard_models import DashboardQuery
from ..errors import dashboard_error

router = APIRouter(prefix="/reports", tags=["reports"])


def owner(request: Request) -> str | JSONResponse:
    try:
        secret = (
            Path(settings.jwt_secret_file).read_text(encoding="utf-8").strip()
            if settings.jwt_secret_file
            else settings.jwt_secret
        )
        parts = request.headers.get("authorization", "").split()
        if len(parts) != 2 or parts[0].lower() != "bearer" or not secret:
            return dashboard_error(
                401, "INVALID_AUTHENTICATION", "A valid user token is required"
            )
        claims = jwt.decode(
            parts[1],
            secret,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer or None,
            audience=settings.jwt_audience or None,
            options={"require": ["sub", "exp"]},
        )
        if (
            claims.get("kind") != "user"
            or not isinstance(claims.get("sub"), str)
            or not claims["sub"].strip()
        ):
            return dashboard_error(
                403, "USER_IDENTITY_REQUIRED", "A valid user identity is required"
            )
        return claims["sub"]
    except (jwt.PyJWTError, ValueError, OSError):
        return dashboard_error(
            401, "INVALID_AUTHENTICATION", "A valid user token is required"
        )


def store() -> ReportStore | None:
    return (
        ReportStore(settings.reports_database_url)
        if settings.reports_database_url
        else None
    )


def pdf_response(pdf: bytes, report_id: UUID, correlation: str) -> Response:
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="pubtube-report-{report_id}.pdf"',
            "Cache-Control": "no-store",
            "X-Correlation-Id": correlation,
        },
    )


async def generate(
    request: Request,
    user_id: str,
    from_: str | None,
    to: str | None,
    state: str | None,
    report_id: UUID,
) -> bytes | JSONResponse:
    try:
        query = DashboardQuery.model_validate({"from": from_, "to": to})
    except (ValidationError, OverflowError):
        return dashboard_error(422, "INVALID_DATE_RANGE", "Invalid date range")
    if state not in (None, "scheduled", "published", "failed"):
        return dashboard_error(422, "INVALID_STATE", "Invalid state")
    if (
        query.from_
        and query.to
        and query.to - query.from_
        > timedelta(days=settings.reports_max_date_range_days)
    ):
        return dashboard_error(
            422, "DATE_RANGE_LIMIT", "Report date range exceeds limit"
        )
    projection = getattr(request.app.state, "publication_projection", None)
    try:
        if projection is not None:
            counts, rows = await asyncio.to_thread(
                projection.report_snapshot,
                user_id,
                from_at=query.from_,
                to_at=query.to,
                state=state,
                max_rows=settings.reports_max_rows,
            )
        elif settings.m3_url:
            counts_model = await read_counts(
                settings.m3_url,
                request.headers["authorization"],
                user_id,
                request.headers.get("x-correlation-id", ""),
                query,
                state,
            )
            counts, rows = counts_model.model_dump(), None
        else:
            return dashboard_error(
                503, "DASHBOARD_UNAVAILABLE", "Publication source is unavailable"
            )
        return await asyncio.to_thread(
            render_report,
            report_id=report_id,
            from_at=query.from_,
            to_at=query.to,
            counts=counts,
            rows=rows,
            generated_at=datetime.now(UTC),
            max_bytes=settings.reports_max_pdf_size_bytes,
        )
    except ProjectionNotReady as exc:
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "code": "DASHBOARD_NOT_SYNCHRONIZED",
                "message": "Publication source is not synchronized",
                "syncStatus": exc.state,
            },
        )
    except OverflowError:
        return dashboard_error(422, "REPORT_ROWS_LIMIT", "Report has too many rows")
    except ValueError as exc:
        if str(exc) == "PDF_SIZE_LIMIT":
            return dashboard_error(422, "PDF_SIZE_LIMIT", "PDF exceeds size limit")
        return dashboard_error(422, "INVALID_REPORT", "Invalid report input")
    except httpx.TimeoutException:
        return dashboard_error(504, "DASHBOARD_TIMEOUT", "Publication source timed out")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403):
            return dashboard_error(
                exc.response.status_code, "M3_AUTH_ERROR", "Publication access denied"
            )
        return dashboard_error(
            503, "DASHBOARD_UNAVAILABLE", "Publication source is unavailable"
        )
    except (InvalidHistory, httpx.HTTPError, psycopg.Error):
        return dashboard_error(
            503, "DASHBOARD_UNAVAILABLE", "Publication source is unavailable"
        )


@router.get(
    "/pdf",
    responses={
        200: {"content": {"application/pdf": {}}},
        401: {},
        403: {},
        422: {},
        429: {},
        503: {},
        504: {},
    },
)
async def export_pdf(
    request: Request,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    state: str | None = None,
):
    if not settings.reports_enabled:
        return dashboard_error(503, "REPORTS_DISABLED", "Reports are disabled")
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    report_id = uuid4()
    started = perf_counter()
    result = await generate(request, user_id, from_, to, state, report_id)
    request.app.state.report_generation_duration.observe(perf_counter() - started)
    if isinstance(result, JSONResponse):
        request.app.state.report_generation.labels(outcome="failed").inc()
    else:
        request.app.state.report_generation.labels(outcome="generated").inc()
        request.app.state.report_size.observe(len(result))
    return (
        result
        if isinstance(result, JSONResponse)
        else pdf_response(
            result, report_id, request.headers.get("x-correlation-id", "")
        )
    )


class SchedulePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    frequency: str | None = None
    local_time: str | None = None
    timezone: str | None = None
    day_of_week: int | None = Field(default=None, ge=0, le=6)
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    period_definition: str | None = None
    filters: dict | None = None
    enabled: bool | None = None
    email_delivery_enabled: bool | None = None


def require_store() -> ReportStore | JSONResponse:
    result = store()
    return (
        result
        if result
        else dashboard_error(
            503, "REPORTS_UNAVAILABLE", "Report persistence is not configured"
        )
    )


@router.post("/schedules", status_code=201)
async def create_schedule(request: Request, body: ScheduleInput):
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    db = require_store()
    if isinstance(db, JSONResponse):
        return db
    try:
        return {
            "status": "ok",
            "data": await asyncio.to_thread(
                db.create_schedule,
                user_id,
                body,
                settings.reports_max_schedules_per_user,
            ),
        }
    except ValueError:
        return dashboard_error(422, "INVALID_SCHEDULE", "Invalid schedule")
    except OverflowError:
        return dashboard_error(409, "SCHEDULE_LIMIT", "Schedule limit reached")
    except psycopg.Error:
        return dashboard_error(
            503, "REPORTS_UNAVAILABLE", "Report persistence unavailable"
        )


@router.get("/schedules")
async def list_schedules(
    request: Request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)
):
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    db = require_store()
    if isinstance(db, JSONResponse):
        return db
    try:
        return {
            "status": "ok",
            "data": await asyncio.to_thread(db.list_schedules, user_id, limit, offset),
        }
    except psycopg.Error:
        return dashboard_error(
            503, "REPORTS_UNAVAILABLE", "Report persistence unavailable"
        )


@router.get("/schedules/{schedule_id}")
async def get_schedule(request: Request, schedule_id: UUID):
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    db = require_store()
    if isinstance(db, JSONResponse):
        return db
    row = await asyncio.to_thread(db.get_schedule, user_id, schedule_id)
    return (
        {"status": "ok", "data": row}
        if row
        else dashboard_error(404, "SCHEDULE_NOT_FOUND", "Schedule not found")
    )


@router.patch("/schedules/{schedule_id}")
async def update_schedule(request: Request, schedule_id: UUID, patch: SchedulePatch):
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    db = require_store()
    if isinstance(db, JSONResponse):
        return db
    try:
        row = await asyncio.to_thread(
            db.update_schedule,
            user_id,
            schedule_id,
            patch.model_dump(exclude_unset=True),
        )
    except ValueError:
        return dashboard_error(422, "INVALID_SCHEDULE", "Invalid schedule")
    return (
        {"status": "ok", "data": row}
        if row
        else dashboard_error(404, "SCHEDULE_NOT_FOUND", "Schedule not found")
    )


@router.delete("/schedules/{schedule_id}", status_code=204)
async def delete_schedule(request: Request, schedule_id: UUID):
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    db = require_store()
    if isinstance(db, JSONResponse):
        return db
    deleted = await asyncio.to_thread(db.delete_schedule, user_id, schedule_id)
    return (
        Response(status_code=204)
        if deleted
        else dashboard_error(404, "SCHEDULE_NOT_FOUND", "Schedule not found")
    )


@router.post("/schedules/{schedule_id}/run", status_code=201)
async def run_now(request: Request, schedule_id: UUID):
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    db = require_store()
    if isinstance(db, JSONResponse):
        return db
    schedule = await asyncio.to_thread(db.get_schedule, user_id, schedule_id)
    if not schedule:
        return dashboard_error(404, "SCHEDULE_NOT_FOUND", "Schedule not found")
    now = datetime.now(UTC)
    period_from, period_to = db.period_for(
        schedule["period_definition"], now, schedule["timezone"]
    )
    run_id = await asyncio.to_thread(
        db.create_run,
        user_id,
        schedule_id,
        "manual",
        now,
        period_from,
        period_to,
        request.headers.get("x-correlation-id", ""),
        schedule["email_delivery_enabled"],
    )
    started = perf_counter()
    result = await generate(
        request,
        user_id,
        period_from.isoformat(),
        period_to.isoformat(),
        schedule["filters"].get("state"),
        run_id,
    )
    request.app.state.report_generation_duration.observe(perf_counter() - started)
    if isinstance(result, JSONResponse):
        request.app.state.report_generation.labels(outcome="failed").inc()
        await asyncio.to_thread(
            db.finish_run,
            user_id,
            run_id,
            None,
            "REPORT_SOURCE_UNAVAILABLE",
            settings.reports_retention_days,
        )
    else:
        request.app.state.report_generation.labels(outcome="generated").inc()
        request.app.state.report_size.observe(len(result))
        await asyncio.to_thread(
            db.finish_run,
            user_id,
            run_id,
            result,
            None,
            settings.reports_retention_days,
        )
        delivery = getattr(request.app.state, "report_delivery", None)
        if schedule["email_delivery_enabled"] and not settings.reports_email_enabled:
            await asyncio.to_thread(
                db.set_delivery, user_id, run_id, "blocked", "EMAIL_DISABLED"
            )
        elif schedule["email_delivery_enabled"] and delivery is not None:
            try:
                outcome = await delivery.deliver_report(
                    owner_id=user_id,
                    run_id=run_id,
                    pdf=result,
                    correlation_id=request.headers.get("x-correlation-id", ""),
                )
                await asyncio.to_thread(
                    db.set_delivery, user_id, run_id, outcome.status, outcome.error_code
                )
            except Exception:  # noqa: BLE001 - delivery failures cannot invalidate persisted PDF
                await asyncio.to_thread(
                    db.set_delivery, user_id, run_id, "blocked", "DELIVERY_UNAVAILABLE"
                )
    row = await asyncio.to_thread(db.get_run, user_id, run_id)
    if schedule["email_delivery_enabled"]:
        request.app.state.report_delivery_total.labels(status=row["delivery_status"]).inc()
    return {"status": "ok", "data": row}


@router.get("/runs")
async def list_runs(
    request: Request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)
):
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    db = require_store()
    if isinstance(db, JSONResponse):
        return db
    return {
        "status": "ok",
        "data": await asyncio.to_thread(db.list_runs, user_id, limit, offset),
    }


@router.get("/runs/{run_id}")
async def get_run(request: Request, run_id: UUID):
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    db = require_store()
    if isinstance(db, JSONResponse):
        return db
    row = await asyncio.to_thread(db.get_run, user_id, run_id)
    return (
        {"status": "ok", "data": row}
        if row
        else dashboard_error(404, "RUN_NOT_FOUND", "Run not found")
    )


@router.get(
    "/runs/{run_id}/download", responses={200: {"content": {"application/pdf": {}}}}
)
async def download_run(request: Request, run_id: UUID):
    user_id = owner(request)
    if isinstance(user_id, JSONResponse):
        return user_id
    db = require_store()
    if isinstance(db, JSONResponse):
        return db
    pdf = await asyncio.to_thread(db.get_artifact, user_id, run_id)
    return (
        pdf_response(pdf, run_id, request.headers.get("x-correlation-id", ""))
        if pdf
        else dashboard_error(404, "RUN_NOT_FOUND", "Report not found")
    )
