"""Private notification service. User JWTs are independently verified."""

import os
from pathlib import Path
from uuid import UUID

import jwt
import psycopg
from fastapi import FastAPI, Header, Query
from fastapi.responses import JSONResponse

from .repository import NotificationRepository

app = FastAPI(title="PubTube Notifications")


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"status": "error", "code": code, "message": message})


@app.get("/health")
def health():
    """Provide a process health check."""
    return {"status": "ok"}


@app.get("/notifications")
def notifications(authorization: str = Header(default=""), unread_only: bool = Query(False, alias="unreadOnly")):
    """Verify the original bearer token and query only its subject."""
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
        recipient = UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError, TypeError, KeyError, OSError):
        return _error(401, "INVALID_AUTHENTICATION", "Invalid authentication credentials")
    try:
        database_url = os.getenv("NOTIFICATIONS_DATABASE_URL", "")
        if not database_url:
            raise psycopg.OperationalError("database not configured")
        result = NotificationRepository(database_url).list_for_recipient(recipient, unread_only)
    except psycopg.Error:
        return _error(503, "NOTIFICATIONS_UNAVAILABLE", "Notifications are temporarily unavailable")
    return {"status": "ok", "data": {"notifications": [item.model_dump(mode="json") for item in result]}}
