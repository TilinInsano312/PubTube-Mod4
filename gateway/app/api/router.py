"""Top-level router for the Gateway's HTTP API."""

from fastapi import APIRouter

from .routes.dashboard import router as dashboard_router
from .routes.reports import router as reports_router
from .routes.events import router as events_router
from .routes.notifications import router as notifications_router
from .routes.health import router as health_router
from .routes.module1 import router as module1_router
from .routes.module2 import router as module2_router
from .routes.module3 import router as module3_router


# All Gateway HTTP routes are grouped below the /api prefix.
api_router = APIRouter(prefix="/api")

# Module 4-owned technical routes currently exposed by the Gateway.
api_router.include_router(health_router)
api_router.include_router(dashboard_router)
api_router.include_router(reports_router)
api_router.include_router(events_router)
api_router.include_router(notifications_router)

# Module routes are explicit so each public contract has one downstream owner.
api_router.include_router(module1_router)
api_router.include_router(module2_router)
api_router.include_router(module3_router)
