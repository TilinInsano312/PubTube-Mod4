"""Public dashboard endpoint and temporal filter validation."""

from typing import Annotated
from pathlib import Path
import asyncio

import httpx
import jwt
import psycopg
from fastapi import APIRouter, Depends, Query, Request, Security
from fastapi.encoders import jsonable_encoder
from fastapi.security import HTTPBearer
from pydantic import ValidationError
from starlette.responses import JSONResponse

from ..dashboard_models import DashboardCounts, DashboardError, DashboardQuery, DashboardResponse
from ..errors import dashboard_error
from ...services.dashboard import DashboardAggregator, PublicationDashboardAdapter
from ...services.publication_dashboard import PublicationDashboardService
from ...core.config import settings
from ...services.m3_history import InvalidHistory, read_counts
from ...projection import ProjectionNotReady, PublicationProjection


router = APIRouter(tags=["dashboard"])
bearer = HTTPBearer(auto_error=False)


def get_dashboard_aggregator(request: Request) -> DashboardAggregator | None:
    """Return the aggregator registered by the application integration."""

    aggregator = getattr(request.app.state, "dashboard_aggregator", None)
    if isinstance(aggregator, PublicationDashboardService):
        return PublicationDashboardAdapter(aggregator)
    return aggregator


@router.get(
    "/dashboard",
    response_model=DashboardResponse,
    summary="Get aggregated publication states",
    description=(
        "Returns scheduled, published and failed counts. Filters are optional and "
        "inclusive. Use YYYY-MM-DD (whole UTC days) or ISO timestamps with a timezone. "
        "The PostgreSQL projection requires an authenticated user JWT."
    ),
    dependencies=[Security(bearer)],
    responses={
        401: {"model": DashboardError, "description": "Missing or invalid JWT"},
        403: {"model": DashboardError, "description": "User token required"},
        422: {"model": DashboardError, "description": "Invalid date or reversed range"},
        500: {"model": DashboardError, "description": "Aggregation failed"},
        503: {"model": DashboardError, "description": "Aggregator unavailable"},
        504: {"model": DashboardError, "description": "Aggregation timed out"},
    },
)
async def get_dashboard(
    request: Request,
    from_: Annotated[
        str | None,
        Query(alias="from", description="Inclusive start: YYYY-MM-DD or timestamp with timezone"),
    ] = None,
    to: Annotated[
        str | None,
        Query(description="Inclusive end: YYYY-MM-DD or timestamp with timezone"),
    ] = None,
    state: Annotated[str | None, Query(pattern="^(scheduled|published|failed)$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    aggregator: DashboardAggregator | None = Depends(get_dashboard_aggregator),
) -> DashboardResponse | JSONResponse:
    """Validate the temporal range and request aggregated publication counts."""

    try:
        filters = DashboardQuery.model_validate({"from": from_, "to": to})
    except (ValidationError, OverflowError):
        return dashboard_error(
            422,
            "INVALID_DATE_RANGE",
            "Use valid ISO dates or timestamps with timezone, with from <= to",
        )

    projection = getattr(request.app.state, "publication_projection", None)
    if projection is not None or settings.m3_url:
        try:
            secret = Path(settings.jwt_secret_file).read_text(encoding="utf-8").strip() if settings.jwt_secret_file else settings.jwt_secret
            if not secret:
                return dashboard_error(503, "DASHBOARD_UNAVAILABLE", "Dashboard authentication is not configured")
            parts = request.headers.get("authorization", "").split()
            if len(parts) != 2 or parts[0].lower() != "bearer":
                return dashboard_error(401, "INVALID_AUTHENTICATION", "A valid user token is required")
            claims = jwt.decode(parts[1], secret, algorithms=[settings.jwt_algorithm],
                                issuer=settings.jwt_issuer or None, audience=settings.jwt_audience or None,
                                options={"require": ["exp", "sub"] + (["iss"] if settings.jwt_issuer else []) + (["aud"] if settings.jwt_audience else [])})
            if claims.get("kind") != "user" or not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
                return dashboard_error(403, "USER_IDENTITY_REQUIRED", "A valid user identity is required")
            if projection is None:
                try:
                    counts = await read_counts(
                        settings.m3_url, request.headers["authorization"], claims["sub"],
                        request.headers.get("x-correlation-id", ""), filters, state,
                    )
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code in (401, 403):
                        return dashboard_error(exc.response.status_code, "M3_AUTH_ERROR", "Publication access denied")
                    return dashboard_error(503, "DASHBOARD_UNAVAILABLE", "Publication history unavailable")
                except httpx.TimeoutException:
                    return dashboard_error(504, "DASHBOARD_TIMEOUT", "Publication history timed out")
                except (InvalidHistory, httpx.HTTPError, ValidationError):
                    return dashboard_error(503, "DASHBOARD_UNAVAILABLE", "Publication history unavailable")
                return DashboardResponse(data=counts)
            if isinstance(projection, PublicationProjection) and not getattr(request.app.state, "projection_migrated", False):
                await asyncio.to_thread(projection.migrate)
                request.app.state.projection_migrated = True
            counts, rows = await asyncio.to_thread(projection.query, claims["sub"], from_at=filters.from_,
                                                   to_at=filters.to, state=state, limit=limit,
                                                   offset=offset, require_ready=True)
            counts = DashboardCounts.model_validate(counts).model_dump()
            return JSONResponse(content=jsonable_encoder({"status": "ok", "data": {**counts,
                "items": rows, "limit": limit, "offset": offset, "syncStatus": "ready"}}))
        except ProjectionNotReady as exc:
            return JSONResponse(status_code=503, content={"status": "error", "code": "DASHBOARD_NOT_SYNCHRONIZED",
                                                        "message": "Publication source is not synchronized", "syncStatus": exc.state})
        except TimeoutError:
            return dashboard_error(504, "DASHBOARD_TIMEOUT", "Dashboard aggregation timed out")
        except OSError:
            return dashboard_error(503, "DASHBOARD_UNAVAILABLE", "Dashboard authentication is unavailable")
        except ValidationError:
            return dashboard_error(500, "DASHBOARD_ERROR", "Dashboard aggregation failed")
        except (jwt.PyJWTError, ValueError):
            return dashboard_error(401, "INVALID_AUTHENTICATION", "A valid user token is required")
        except psycopg.Error:
            return dashboard_error(503, "DASHBOARD_UNAVAILABLE", "Publication source is unavailable")
        except Exception:
            return dashboard_error(500, "DASHBOARD_ERROR", "Dashboard aggregation failed")

    # Legacy aggregators have no owner parameter and cannot authorize data.
    # Never call one even when supplied through application state or dependency injection.
    return dashboard_error(503, "DASHBOARD_UNAVAILABLE", "Dashboard aggregation is not available")
