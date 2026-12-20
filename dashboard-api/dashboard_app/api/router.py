"""Public dashboard HTTP API."""

from fastapi import APIRouter

from .routes.dashboard import router as dashboard_router
from .routes.reports import router as reports_router

api_router = APIRouter(prefix="/api")
api_router.include_router(dashboard_router)
api_router.include_router(reports_router)
