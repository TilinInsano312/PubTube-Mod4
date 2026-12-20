"""Public authenticated report routes; Dashboard owns all report logic."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, Security
from fastapi.security import HTTPBearer

from ...services.upstreams import UpstreamModule, UpstreamService
from ..dependencies import get_upstream_service
from .proxy import proxy_request, quote_path_segment

router = APIRouter(
    tags=["reports"], dependencies=[Security(HTTPBearer(auto_error=False))]
)
Upstream = Annotated[UpstreamService, Depends(get_upstream_service)]


async def forward(request: Request, upstream: UpstreamService, path: str) -> Response:
    return await proxy_request(request, upstream, UpstreamModule.DASHBOARD, path)


@router.get(
    "/reports/pdf",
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
async def report_pdf(request: Request, upstream: Upstream) -> Response:
    return await forward(request, upstream, "/api/reports/pdf")


@router.get("/reports/schedules")
async def list_schedules(request: Request, upstream: Upstream) -> Response:
    return await forward(request, upstream, "/api/reports/schedules")


@router.post("/reports/schedules", status_code=201)
async def create_schedule(request: Request, upstream: Upstream) -> Response:
    return await forward(request, upstream, "/api/reports/schedules")


@router.get("/reports/schedules/{schedule_id}")
async def get_schedule(
    request: Request, schedule_id: str, upstream: Upstream
) -> Response:
    return await forward(
        request, upstream, "/api/reports/schedules/" + quote_path_segment(schedule_id)
    )


@router.patch("/reports/schedules/{schedule_id}")
async def patch_schedule(
    request: Request, schedule_id: str, upstream: Upstream
) -> Response:
    return await forward(
        request, upstream, "/api/reports/schedules/" + quote_path_segment(schedule_id)
    )


@router.delete("/reports/schedules/{schedule_id}", status_code=204)
async def delete_schedule(
    request: Request, schedule_id: str, upstream: Upstream
) -> Response:
    return await forward(
        request, upstream, "/api/reports/schedules/" + quote_path_segment(schedule_id)
    )


@router.post("/reports/schedules/{schedule_id}/run", status_code=201)
async def run_schedule(
    request: Request, schedule_id: str, upstream: Upstream
) -> Response:
    return await forward(
        request,
        upstream,
        "/api/reports/schedules/" + quote_path_segment(schedule_id) + "/run",
    )


@router.get("/reports/runs")
async def list_runs(request: Request, upstream: Upstream) -> Response:
    return await forward(request, upstream, "/api/reports/runs")


@router.get("/reports/runs/{run_id}")
async def get_run(request: Request, run_id: str, upstream: Upstream) -> Response:
    return await forward(
        request, upstream, "/api/reports/runs/" + quote_path_segment(run_id)
    )


@router.get(
    "/reports/runs/{run_id}/download",
    responses={200: {"content": {"application/pdf": {}}}},
)
async def download_run(request: Request, run_id: str, upstream: Upstream) -> Response:
    return await forward(
        request,
        upstream,
        "/api/reports/runs/" + quote_path_segment(run_id) + "/download",
    )
