"""Private notification service. User JWTs are independently verified."""

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import jwt
import psycopg
from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .consumer import consumer_from_environment
from .delivery_destinations import ConfiguredDestinations
from .delivery_worker import DeliveryWorker
from .repository import NotificationRepository
from .smtp import SMTPProvider
from .webhook import WebhookConfig, WebhookProvider


@asynccontextmanager
async def lifespan(app: FastAPI):
    consumer = consumer_from_environment()
    app.state.consumer = consumer
    app.state.smtp_provider = SMTPProvider.from_environment()
    webhook_config = WebhookConfig.from_env()
    destinations = ConfiguredDestinations(
        json.loads(os.getenv("NOTIFICATIONS_DELIVERY_DESTINATIONS") or "{}"), webhook_config,
    )
    app.state.discord_provider = WebhookProvider("discord", webhook_config, destinations)
    app.state.slack_provider = WebhookProvider("slack", webhook_config, destinations)
    senders = {}
    if app.state.smtp_provider.enabled:
        senders["email"] = app.state.smtp_provider
    if webhook_config.enabled:
        for platform in ("discord", "slack"):
            if getattr(webhook_config, f"{platform}_url"):
                senders[platform] = getattr(app.state, f"{platform}_provider")
    stop = asyncio.Event()
    worker = None
    if consumer:
        consumer.delivery_channels = tuple(senders)
        await consumer.start()
        if senders:
            delivery = DeliveryWorker(consumer.repository.database_url, senders, destinations)
            worker = asyncio.create_task(delivery.run(stop))
    try:
        yield
    finally:
        try:
            if consumer:
                await consumer.close()
        finally:
            stop.set()
            if worker:
                await worker


app = FastAPI(title="PubTube Notifications", lifespan=lifespan)


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"status": "error", "code": code, "message": message})


def _recipient(authorization: str) -> UUID | JSONResponse:
    """Obtain identity solely from a verified user JWT, never caller headers."""
    parts = authorization.split()
    secret_file = os.getenv("JWT_SECRET_FILE", "")
    try:
        secret = Path(secret_file).read_text(encoding="utf-8").strip() if secret_file else os.getenv("JWT_SECRET", "")
        if len(parts) != 2 or parts[0].lower() != "bearer" or not secret:
            raise ValueError("missing credentials")
        issuer, audience = os.getenv("JWT_ISSUER", ""), os.getenv("JWT_AUDIENCE", "")
        claims = jwt.decode(parts[1], secret, algorithms=[os.getenv("JWT_ALGORITHM", "HS256")],
                            issuer=issuer or None, audience=audience or None,
                            options={"require": ["exp", "sub"] + (["iss"] if issuer else []) + (["aud"] if audience else [])})
        if claims.get("kind") != "user":
            return _error(403, "USER_IDENTITY_REQUIRED", "A valid user identity is required")
        return UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError, TypeError, KeyError, OSError):
        return _error(401, "INVALID_AUTHENTICATION", "Invalid authentication credentials")


def _repository() -> NotificationRepository:
    database_url = os.getenv("NOTIFICATIONS_DATABASE_URL", "")
    if not database_url:
        raise psycopg.OperationalError("database not configured")
    return NotificationRepository(database_url)


def _unavailable() -> JSONResponse:
    return _error(503, "NOTIFICATIONS_UNAVAILABLE", "Notifications are temporarily unavailable")


@app.get("/health")
def health():
    """Provide a process health check."""
    return {"status": "ok"}


@app.get("/notifications")
def notifications(authorization: str = Header(default=""), unread_only: bool = Query(False, alias="unreadOnly"),
                  limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    """Return a bounded page of the verified user's notifications."""
    recipient = _recipient(authorization)
    if isinstance(recipient, JSONResponse):
        return recipient
    try:
        result = _repository().list_for_recipient(recipient, unread_only, limit, offset)
    except psycopg.Error:
        return _unavailable()
    return {"status": "ok", "data": {"notifications": [item.model_dump(mode="json") for item in result]}}


@app.get("/notifications/unread-count")
def unread_count(authorization: str = Header(default="")):
    recipient = _recipient(authorization)
    if isinstance(recipient, JSONResponse):
        return recipient
    try:
        count = _repository().unread_count(recipient)
    except psycopg.Error:
        return _unavailable()
    return {"status": "ok", "data": {"count": count}}


@app.get("/notifications/stream")
async def stream_notifications(
    request: Request,
    authorization: str = Header(default=""),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
):
    """Stream persisted notifications with a durable owner-scoped cursor."""
    if os.getenv("NOTIFICATIONS_STREAM_ENABLED", "false").lower() != "true":
        return _unavailable()
    recipient = _recipient(authorization)
    if isinstance(recipient, JSONResponse):
        return recipient
    try:
        last_id = UUID(last_event_id) if last_event_id is not None else None
        repository = _repository()
        page = await asyncio.to_thread(repository.stream_after, recipient, last_id)
    except ValueError:
        return _error(400, "INVALID_EVENT_CURSOR", "Invalid or unavailable event cursor")
    except psycopg.Error:
        return _unavailable()

    async def events():
        nonlocal last_id, page
        idle_seconds = 0
        while not await request.is_disconnected():
            for item in page:
                # A slow client can outlive its token within one replay page.
                if isinstance(_recipient(authorization), JSONResponse):
                    return
                last_id = item.id
                payload = json.dumps(item.model_dump(mode="json"), separators=(",", ":"))
                yield f"id: {item.id}\nevent: notification\ndata: {payload}\n\n"
            if page:
                idle_seconds = 0
            else:
                await asyncio.sleep(2)
                idle_seconds += 2
            if isinstance(_recipient(authorization), JSONResponse):
                return
            if idle_seconds >= 14:
                yield ": heartbeat\n\n"
                idle_seconds = 0
            try:
                page = await asyncio.to_thread(repository.stream_after, recipient, last_id)
            except (ValueError, psycopg.Error):
                logging.getLogger(__name__).warning("Notification stream read failed")
                return

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/notifications/read-all")
def read_all(authorization: str = Header(default="")):
    recipient = _recipient(authorization)
    if isinstance(recipient, JSONResponse):
        return recipient
    try:
        count = _repository().mark_all_read(recipient)
    except psycopg.Error:
        return _unavailable()
    return {"status": "ok", "data": {"updated": count}}


@app.post("/notifications/{notification_id}/read")
def read_one(notification_id: UUID, authorization: str = Header(default="")):
    recipient = _recipient(authorization)
    if isinstance(recipient, JSONResponse):
        return recipient
    try:
        found = _repository().mark_read(recipient, notification_id)
    except psycopg.Error:
        return _unavailable()
    if not found:
        return _error(404, "NOTIFICATION_NOT_FOUND", "Notification not found")
    return {"status": "ok", "data": {"id": str(notification_id), "read": True}}
