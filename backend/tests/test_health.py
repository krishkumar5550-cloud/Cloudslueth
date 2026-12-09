from fastapi.testclient import TestClient

from app.db.session import DatabaseHealthStatus, check_database_health


def test_health_ok_when_database_connected(client: TestClient) -> None:
    client.app.dependency_overrides[check_database_health] = lambda: DatabaseHealthStatus(
        connected=True,
        latency_ms=1.25,
    )

    response = client.get("/health")
    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "cloudsleuth-backend"
    assert body["environment"] == "test"
    assert body["database"]["status"] == "connected"
    assert body["database"]["latency_ms"] == 1.25
    assert body["database"]["error"] is None
    assert "X-Request-ID" in response.headers


def test_health_degraded_when_database_disconnected(client: TestClient) -> None:
    client.app.dependency_overrides[check_database_health] = lambda: DatabaseHealthStatus(
        connected=False,
        error="connection refused",
    )

    response = client.get("/api/v1/health")
    assert response.status_code == 503

    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"]["status"] == "disconnected"
    assert body["database"]["error"] == "connection refused"


def test_not_found_returns_structured_error_envelope(client: TestClient) -> None:
    response = client.get("/nonexistent-route")
    assert response.status_code == 404

    body = response.json()
    assert body["error"]["code"] == "http_404"
    assert body["error"]["message"] == "Not Found"
    assert "request_id" in body["error"]
