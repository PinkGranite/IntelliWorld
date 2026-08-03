from fastapi import APIRouter, Response, status

from app.database import database_is_ready
from app.schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    ready = await database_is_ready()
    return HealthResponse(
        status="ok" if ready else "degraded",
        database="ready" if ready else "unavailable",
        version="0.1.0",
    )


@router.get("/ready", response_model=HealthResponse)
async def readiness(response: Response) -> HealthResponse:
    ready = await database_is_ready()
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthResponse(
        status="ok" if ready else "degraded",
        database="ready" if ready else "unavailable",
        version="0.1.0",
    )
