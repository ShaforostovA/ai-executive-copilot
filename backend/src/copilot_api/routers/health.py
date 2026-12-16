from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from copilot_api.infrastructure.semantic.qdrant import VectorStoreError
from copilot_api.schemas.health import (
    HealthResponse,
    ReadinessChecks,
    ReadinessResponse,
)

router = APIRouter(tags=["health"])


@router.get("/healthz", response_model=HealthResponse)
def healthz() -> HealthResponse:
    return HealthResponse()


async def _semantic_status(request: Request) -> str:
    if not request.app.state.settings.semantic_enabled:
        return "disabled"
    healthcheck = getattr(request.app.state.semantic_store, "healthcheck", None)
    if healthcheck is None:
        return "ok"
    try:
        await healthcheck()
    except (VectorStoreError, OSError, TimeoutError):
        return "error"
    return "ok"


@router.get("/readyz", response_model=ReadinessResponse)
async def readyz(request: Request) -> JSONResponse:
    semantic = await _semantic_status(request)
    if request.app.state.settings.use_demo_repository:
        payload = ReadinessResponse(
            status="ready" if semantic != "error" else "not_ready",
            checks=ReadinessChecks(database="disabled", semantic=semantic),
        )
        return JSONResponse(
            status_code=200 if semantic != "error" else 503,
            content=payload.model_dump(mode="json"),
        )
    try:
        async with request.app.state.session_factory() as session:
            await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError, TimeoutError):
        payload = ReadinessResponse(
            status="not_ready",
            checks=ReadinessChecks(database="error", semantic=semantic),
        )
        return JSONResponse(
            status_code=503,
            content=payload.model_dump(mode="json"),
        )
    payload = ReadinessResponse(
        status="ready" if semantic != "error" else "not_ready",
        checks=ReadinessChecks(database="ok", semantic=semantic),
    )
    return JSONResponse(
        status_code=200 if semantic != "error" else 503,
        content=payload.model_dump(mode="json"),
    )
