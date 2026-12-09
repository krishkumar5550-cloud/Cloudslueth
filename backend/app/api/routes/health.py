from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.db.session import DatabaseHealthStatus, check_database_health

router = APIRouter(tags=["health"])


class DatabaseHealthResponse(BaseModel):
    status: Literal["connected", "disconnected"]
    latency_ms: float | None = None
    error: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    service: str
    version: str
    environment: str
    timestamp: datetime
    database: DatabaseHealthResponse


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service and database health check",
)
def health_check(
    response: Response,
    settings: Settings = Depends(get_settings),
    db_status: DatabaseHealthStatus = Depends(check_database_health),
) -> HealthResponse:
    """Verify backend service availability and PostgreSQL connectivity."""
    if not db_status.connected:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponse(
        status="ok" if db_status.connected else "degraded",
        service="cloudsleuth-backend",
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(timezone.utc),
        database=DatabaseHealthResponse(
            status="connected" if db_status.connected else "disconnected",
            latency_ms=db_status.latency_ms,
            error=db_status.error,
        ),
    )
