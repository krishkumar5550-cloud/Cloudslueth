import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import request_id_var

logger = logging.getLogger(__name__)


def _error_payload(
    code: str,
    message: str,
    request_id: str | None = None,
    details: Any = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {
        "code": code,
        "message": message,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    resolved_req_id = request_id or request_id_var.get()
    if resolved_req_id:
        error["request_id"] = resolved_req_id
    if details is not None:
        error["details"] = details
    return {"error": error}


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers so errors are logged and returned consistently."""

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or request_id_var.get()
        logger.warning(
            "HTTP %s on %s %s: %s",
            exc.status_code,
            request.method,
            request.url.path,
            exc.detail,
            extra={"operation": f"{request.method} {request.url.path}", "error_code": f"http_{exc.status_code}"},
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(
                code=f"http_{exc.status_code}",
                message=str(exc.detail),
                request_id=request_id,
            ),
            headers={"X-Request-ID": request_id} if request_id else None,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or request_id_var.get()
        sanitized_details: list[dict[str, Any]] = []
        readable_parts: list[str] = []
        for err in exc.errors():
            loc = [str(part) for part in err.get("loc", ()) if part != "body"]
            field_name = ".".join(loc) if loc else "request"
            msg = str(err.get("msg", "Invalid value."))
            sanitized_details.append(
                {
                    "loc": list(err.get("loc", ())),
                    "field": field_name,
                    "msg": msg,
                    "type": str(err.get("type", "value_error")),
                }
            )
            readable_parts.append(f"{field_name}: {msg}")

        summary_msg = (
            "; ".join(readable_parts)
            if readable_parts
            else "Request validation failed."
        )
        logger.warning(
            "Validation error on %s %s: %s",
            request.method,
            request.url.path,
            summary_msg,
            extra={"operation": f"{request.method} {request.url.path}", "error_code": "validation_error"},
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=_error_payload(
                code="validation_error",
                message=summary_msg,
                request_id=request_id,
                details=sanitized_details,
            ),
            headers={"X-Request-ID": request_id} if request_id else None,
        )

    @app.exception_handler(SQLAlchemyError)
    async def sqlalchemy_exception_handler(
        request: Request, exc: SQLAlchemyError
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or request_id_var.get()
        logger.exception(
            "Database error on %s %s",
            request.method,
            request.url.path,
            exc_info=exc,
            extra={"operation": f"{request.method} {request.url.path}", "error_code": "database_error"},
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=_error_payload(
                code="database_error",
                message="Database operation failed.",
                request_id=request_id,
            ),
            headers={"X-Request-ID": request_id} if request_id else None,
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or request_id_var.get()
        logger.exception(
            "Unhandled error on %s %s",
            request.method,
            request.url.path,
            exc_info=exc,
            extra={"operation": f"{request.method} {request.url.path}", "error_code": "internal_server_error"},
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_error_payload(
                code="internal_server_error",
                message="An unexpected internal error occurred.",
                request_id=request_id,
            ),
            headers={"X-Request-ID": request_id} if request_id else None,
        )
