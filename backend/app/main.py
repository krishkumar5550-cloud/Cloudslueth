import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.api.routes.health import router as health_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from datetime import datetime, timezone
from app.core.logging import configure_logging, request_id_var, user_id_var
from app.core.security import LoginRateLimiter
from app.db.session import check_database_health

logger = logging.getLogger(__name__)
api_rate_limiter = LoginRateLimiter()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run startup and shutdown lifecycle tasks."""
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info(
        "Starting %s (version=%s, environment=%s)",
        settings.app_name,
        settings.app_version,
        settings.environment,
    )
    db_status = check_database_health()
    if db_status.connected:
        logger.info("PostgreSQL connection verified (latency_ms=%s)", db_status.latency_ms)
    else:
        logger.warning("PostgreSQL not reachable on startup: %s", db_status.error)

    yield

    logger.info("Shutting down %s", settings.app_name)


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def security_and_logging_middleware(request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id
        req_token = request_id_var.set(request_id)
        user_token = user_id_var.set(None)
        start = time.perf_counter()

        try:
            active_settings = app.dependency_overrides.get(get_settings, get_settings)()

            # 1. Request size limit enforcement (dataset streaming endpoint enforces its own 100 MB cap)
            is_dataset_upload = request.url.path == "/api/v1/datasets/import"
            content_len = request.headers.get("Content-Length")
            if not is_dataset_upload and content_len and content_len.isdigit():
                if int(content_len) > active_settings.max_request_body_bytes:
                    return JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={
                            "error": {
                                "code": "payload_too_large",
                                "message": "Request payload exceeds maximum allowed size.",
                                "request_id": request_id,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                            }
                        },
                        headers={"X-Request-ID": request_id},
                    )
            if not is_dataset_upload and request.method in ("POST", "PUT", "PATCH"):
                body = await request.body()
                if len(body) > active_settings.max_request_body_bytes:
                    return JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={
                            "error": {
                                "code": "payload_too_large",
                                "message": "Request payload exceeds maximum allowed size.",
                                "request_id": request_id,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                            }
                        },
                        headers={"X-Request-ID": request_id},
                    )

            # 2. Global API rate limiting per client IP
            if request.url.path.startswith("/api/") and active_settings.api_rate_limit_per_minute > 0:
                client_ip = request.client.host if request.client else "unknown"
                if api_rate_limiter.is_blocked(
                    client_ip,
                    max_attempts=active_settings.api_rate_limit_per_minute,
                    window_seconds=60,
                ):
                    return JSONResponse(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        content={
                            "error": {
                                "code": "rate_limit_exceeded",
                                "message": "Too many API requests. Please slow down.",
                                "request_id": request_id,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                            }
                        },
                        headers={"X-Request-ID": request_id},
                    )
                api_rate_limiter.record_failure(client_ip, window_seconds=60)

            response = await call_next(request)

            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
            if request.url.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"

            logger.info(
                "%s %s -> %s",
                request.method,
                request.url.path,
                response.status_code,
                extra={
                    "operation": f"{request.method} {request.url.path}",
                    "duration_ms": duration_ms,
                    "status": response.status_code,
                },
            )
            return response
        finally:
            request_id_var.reset(req_token)
            user_id_var.reset(user_token)

    register_exception_handlers(app)

    # Register CORSMiddleware LAST so it wraps all middleware and error responses.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Accept",
            "X-CSRF-Token",
            "X-API-Key",
            "X-Request-ID",
        ],
    )

    # Expose /health at root and versioned /api/v1/health
    app.include_router(health_router)
    app.include_router(api_router, prefix="/api/v1")

    return app


app = create_app()
