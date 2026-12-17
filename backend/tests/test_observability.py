from __future__ import annotations

import json
import logging

from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.logging import (
    JsonLogFormatter,
    SecretRedactingFilter,
    redact_secrets,
    request_id_var,
    user_id_var,
)
from app.db.session import DatabaseHealthStatus, check_database_health
from app.main import api_rate_limiter, create_app


def test_secret_redaction_and_json_log_formatter() -> None:
    raw = "Authorization: Bearer super-secret-tok password=MyPassword123! api_key=sk-12345 cloudsleuth_session=abc123"
    redacted = redact_secrets(raw)
    assert "super-secret-tok" not in redacted
    assert "MyPassword123!" not in redacted
    assert "sk-12345" not in redacted
    assert "abc123" not in redacted
    assert "[REDACTED]" in redacted

    tok_req = request_id_var.set("req-trace-42")
    tok_user = user_id_var.set("user-99")
    try:
        record = logging.LogRecord(
            name="app.investigation.orchestrator",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Tool call finished api_key=sk-hidden",
            args=(),
            exc_info=None,
        )
        record.operation = "tool:log_analyzer"
        record.duration_ms = 12.5

        SecretRedactingFilter().filter(record)
        formatted = JsonLogFormatter().format(record)
        parsed = json.loads(formatted)

        assert parsed["timestamp"]
        assert parsed["level"] == "INFO"
        assert parsed["logger"] == "app.investigation.orchestrator"
        assert parsed["request_id"] == "req-trace-42"
        assert parsed["user_id"] == "user-99"
        assert parsed["operation"] == "tool:log_analyzer"
        assert parsed["duration_ms"] == 12.5
        assert "sk-hidden" not in parsed["message"]
    finally:
        request_id_var.reset(tok_req)
        user_id_var.reset(tok_user)


def test_health_live_ready_and_component_status() -> None:
    api_rate_limiter.clear_all()
    app = create_app()
    sec_settings = Settings(
        DATABASE_URL="sqlite:///:memory:",
        ENVIRONMENT="production",
        LLM_PROVIDER="openai_compatible",
        LLM_API_KEY="sk-do-not-leak-me",
    )
    app.dependency_overrides[get_settings] = lambda: sec_settings
    app.dependency_overrides[check_database_health] = lambda: DatabaseHealthStatus(
        connected=True, latency_ms=1.1
    )

    with TestClient(app) as client:
        # Liveness probe
        live = client.get("/health/live")
        assert live.status_code == 200
        assert live.json()["status"] == "alive"

        # Readiness probe (connected)
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"

        # Full /health includes AI provider status without leaking API key
        h = client.get("/health")
        assert h.status_code == 200
        body = h.json()
        assert body["ai_provider"]["configured"] is True
        assert body["ai_provider"]["status"] == "configured"
        assert body["simulator_status"] == "available"
        assert "sk-do-not-leak-me" not in h.text

        # Readiness probe (disconnected)
        app.dependency_overrides[check_database_health] = lambda: DatabaseHealthStatus(
            connected=False, error="internal-db-host:5432 refused"
        )
        ready_down = client.get("/health/ready")
        assert ready_down.status_code == 503
        assert ready_down.json()["status"] == "not_ready"
        assert "internal-db-host" not in ready_down.text


def test_correlation_id_propagation_and_unhandled_crash_envelope() -> None:
    api_rate_limiter.clear_all()
    app = create_app()

    @app.get("/_test_crash")
    def _crash():
        raise RuntimeError("secret stack trace details")

    with TestClient(app, raise_server_exceptions=False) as client:
        custom_id = "corr-abc-123"
        resp = client.get("/_test_crash", headers={"X-Request-ID": custom_id})
        assert resp.status_code == 500
        assert resp.headers["X-Request-ID"] == custom_id
        err = resp.json()["error"]
        assert err["code"] == "internal_server_error"
        assert err["request_id"] == custom_id
        assert err["timestamp"]
        assert "secret stack trace details" not in resp.text
