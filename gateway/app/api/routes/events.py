"""Authenticated SSE transport for the Module 4 activity timeline."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from starlette.responses import StreamingResponse

from ..permissions import Permission, require_permission

from ...core.config import settings
from ...events.access import require_user_subject
from ...events.contracts import EventEnvelope
from ...events.runtime import EventRuntime
from ...observability.logging import get_logger
from ...observability.metrics import (
    EVENT_LAG,
    EVENTS_STREAMED,
    EVENT_STREAM_CONNECTIONS,
    EVENT_STREAM_ERRORS,
)
from ..dependencies import get_event_runtime


router = APIRouter(prefix="/events", tags=["events"])
logger = get_logger()
SSE_TRANSPORT = "sse"


@router.get(
    "/stream",
    summary="Stream timeline events over Server-Sent Events",
    response_class=StreamingResponse, dependencies=[Depends(require_permission(Permission.ACTIVITY_READ))])
async def stream_events(
    request: Request,
    runtime: EventRuntime = Depends(get_event_runtime),
    correlation_id: str | None = Query(default=None, alias="correlationId"),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    """Open an authenticated, replayable SSE stream for timeline events."""

    user_id = require_user_subject(request)
    try:
        subscription = await runtime.hub.subscribe(
            user_id=user_id,
            last_event_id=last_event_id,
            correlation_id=correlation_id,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Event stream is temporarily unavailable",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid owner-scoped event cursor") from exc

    EVENT_STREAM_CONNECTIONS.labels(SSE_TRANSPORT).inc()

    async def event_stream():
        try:
            yield f"retry: {settings.events_stream_retry_milliseconds}\n\n"
            while True:
                claims = getattr(request.state, "jwt_claims", {})
                expiration = claims.get("exp") if isinstance(claims, dict) else None
                if isinstance(expiration, (int, float)) and time.time() >= expiration:
                    break
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(
                        subscription.get(),
                        timeout=settings.events_heartbeat_seconds,
                    )
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                if event is None:
                    break
                if await request.is_disconnected():
                    break
                EVENTS_STREAMED.labels(event.type).inc()
                EVENT_LAG.labels(event.type).observe(_event_lag_seconds(event))
                yield format_sse_event(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            EVENT_STREAM_ERRORS.labels(SSE_TRANSPORT, "EVENT_STREAM_ERROR").inc()
            logger.error(
                "event stream failed",
                extra={
                    "errorCode": "EVENT_STREAM_ERROR",
                    "errorReason": type(exc).__name__,
                    "transport": SSE_TRANSPORT,
                },
            )
            yield format_sse_error(
                correlation_id=getattr(request.state, "correlation_id", None),
            )
        finally:
            await runtime.hub.unsubscribe(subscription)
            EVENT_STREAM_CONNECTIONS.labels(SSE_TRANSPORT).dec()
            logger.info(
                "event stream disconnected",
                extra={"transport": SSE_TRANSPORT},
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def format_sse_event(event: EventEnvelope) -> str:
    """Serialize one canonical envelope as an SSE message."""

    return format_sse_message(
        event_name=event.type,
        event_id=event.id,
        data=event.model_dump(by_alias=True, exclude_none=True),
    )


def format_sse_error(*, correlation_id: str | None) -> str:
    """Serialize a safe transport error without leaking implementation details."""

    return format_sse_message(
        event_name="error",
        data={
            "code": "EVENT_STREAM_ERROR",
            "detail": "The event stream encountered a temporary error",
            "correlationId": correlation_id,
        },
    )


def format_sse_message(
    *,
    event_name: str,
    data: dict[str, Any],
    event_id: str | None = None,
) -> str:
    """Build an SSE frame with compact JSON data."""

    lines: list[str] = []
    if event_id:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_name}")
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    lines.extend(f"data: {line}" for line in encoded.splitlines() or [""])
    return "\n".join(lines) + "\n\n"


def _event_lag_seconds(event: EventEnvelope) -> float:
    now = datetime.now(timezone.utc)
    timestamp = event.timestamp_datetime
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return max(0.0, (now - timestamp.astimezone(timezone.utc)).total_seconds())
