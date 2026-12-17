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


class AiProviderHealthResponse(BaseModel):
    provider: str
    configured: bool
    status: Literal["configured", "not_configured"]


class AuthenticationHealthResponse(BaseModel):
    enforce: bool
    require_email_verification: bool
    status: Literal["configured", "disabled"]


class EmailHealthResponse(BaseModel):
    configured: bool
    provider: Literal["resend_smtp", "not_configured"]
    status: Literal["configured", "not_configured"]


class LivenessResponse(BaseModel):
    status: Literal["alive"]
    service: str
    timestamp: datetime


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    database: DatabaseHealthResponse
    timestamp: datetime


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    service: str
    version: str
    environment: str
    timestamp: datetime
    database: DatabaseHealthResponse
    ai_provider: AiProviderHealthResponse
    authentication: AuthenticationHealthResponse
    email: EmailHealthResponse
    simulator_status: Literal["available", "unavailable"]


@router.get(
    "/health/live",
    response_model=LivenessResponse,
    summary="Liveness probe (no external dependencies)",
)
def liveness_check() -> LivenessResponse:
    return LivenessResponse(
        status="alive",
        service="cloudsleuth-backend",
        timestamp=datetime.now(timezone.utc),
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe verifying database connectivity",
)
def readiness_check(
    response: Response,
    settings: Settings = Depends(get_settings),
    db_status: DatabaseHealthStatus = Depends(check_database_health),
) -> ReadinessResponse:
    if not db_status.connected:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    masked_error: str | None = None
    if db_status.error:
        masked_error = (
            db_status.error
            if settings.environment.lower() in ("development", "test")
            else "Database connectivity check failed."
        )

    return ReadinessResponse(
        status="ready" if db_status.connected else "not_ready",
        database=DatabaseHealthResponse(
            status="connected" if db_status.connected else "disconnected",
            latency_ms=db_status.latency_ms,
            error=masked_error,
        ),
        timestamp=datetime.now(timezone.utc),
    )


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service, database, AI provider, and simulator health check",
)
def health_check(
    response: Response,
    settings: Settings = Depends(get_settings),
    db_status: DatabaseHealthStatus = Depends(check_database_health),
) -> HealthResponse:
    """Verify backend service availability without exposing sensitive secrets."""
    if not db_status.connected:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    masked_error: str | None = None
    if db_status.error:
        if settings.environment.lower() in ("development", "test"):
            masked_error = db_status.error
        else:
            masked_error = "Database connectivity check failed."

    ai_configured = (
        settings.llm_provider.lower() != "disabled"
        and settings.llm_api_key is not None
        and bool(settings.llm_api_key.get_secret_value())
    )
    email_configured = bool(
        settings.smtp_host
        and settings.smtp_username
        and settings.smtp_password
        and settings.smtp_password.get_secret_value()
        and settings.smtp_from_email
    )

    return HealthResponse(
        status="ok" if db_status.connected else "degraded",
        service="cloudsleuth-backend",
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(timezone.utc),
        database=DatabaseHealthResponse(
            status="connected" if db_status.connected else "disconnected",
            latency_ms=db_status.latency_ms,
            error=masked_error,
        ),
        ai_provider=AiProviderHealthResponse(
            provider=settings.llm_provider,
            configured=ai_configured,
            status="configured" if ai_configured else "not_configured",
        ),
        authentication=AuthenticationHealthResponse(
            enforce=settings.auth_enforce,
            require_email_verification=settings.auth_require_email_verification,
            status="configured" if settings.auth_enforce else "disabled",
        ),
        email=EmailHealthResponse(
            configured=email_configured,
            provider="resend_smtp" if settings.smtp_host and settings.smtp_host.lower() == "smtp.resend.com" else "not_configured",
            status="configured" if email_configured else "not_configured",
        ),
        simulator_status="available" if db_status.connected else "unavailable",
    )
