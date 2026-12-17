from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app as _backend_app
from app.core.auth import AuthenticatedPrincipal, get_current_principal
from app.core.permissions import ALL_PERMISSIONS
from app.db.base import Base
from app.db.models import DetectedIncident
from app.db.session import get_db
from app.detection.engine import AnomalyDetectionEngine
from app.main import create_app

SIMULATOR_DIR = Path(__file__).resolve().parents[2] / "simulator"
_sim_app_dir = str(SIMULATOR_DIR / "app")
if _sim_app_dir not in _backend_app.__path__:
    _backend_app.__path__.append(_sim_app_dir)

from app.config import IncidentConfig, ScenarioType, SimulationConfig  # noqa: E402
from app.generator import generate_dataset, persist_dataset  # noqa: E402


@pytest.fixture
def sqlite_session() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with TestingSession() as session:
        yield session


def test_telemetry_endpoints_empty_database(sqlite_session: Session) -> None:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: sqlite_session
    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        user_id=None,
        email="test@cloudsleuth.local",
        full_name="Test",
        roles=frozenset({"admin"}),
        permissions=frozenset(ALL_PERMISSIONS.keys()),
    )
    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        user_id=None,
        email="test@cloudsleuth.local",
        full_name="Test",
        roles=frozenset({"admin"}),
        permissions=frozenset(ALL_PERMISSIONS.keys()),
    )

    with TestClient(app) as client:
        assert client.get("/api/v1/telemetry/runs").json() == []
        ov = client.get("/api/v1/telemetry/overview").json()
        assert ov["simulation_run_id"] is None
        assert ov["total_cost_usd"] == 0.0

        costs = client.get("/api/v1/telemetry/costs").json()
        assert costs["simulation_run_id"] is None
        assert client.get("/api/v1/telemetry/deployments").json() == []


def test_telemetry_overview_costs_deployments_and_incident_context(
    sqlite_session: Session,
) -> None:
    ds = generate_dataset(
        SimulationConfig(
            name="ui-telemetry-test",
            seed=42,
            days=4,
            incidents=(
                IncidentConfig(
                    ScenarioType.MISSING_CACHE_CONFIG,
                    start_offset_hours=36.0,
                    duration_hours=10.0,
                ),
            ),
        )
    )
    run_id = persist_dataset(sqlite_session, ds)
    AnomalyDetectionEngine().run(sqlite_session, run_id)
    incident = sqlite_session.execute(
        select(DetectedIncident).where(DetectedIncident.simulation_run_id == run_id)
    ).scalars().first()
    assert incident is not None

    app = create_app()
    app.dependency_overrides[get_db] = lambda: sqlite_session
    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        user_id=None,
        email="test@cloudsleuth.local",
        full_name="Test",
        roles=frozenset({"admin"}),
        permissions=frozenset(ALL_PERMISSIONS.keys()),
    )

    with TestClient(app) as client:
        runs = client.get("/api/v1/telemetry/runs").json()
        assert len(runs) == 1
        assert runs[0]["id"] == str(run_id)

        ov = client.get(f"/api/v1/telemetry/overview?simulation_run_id={run_id}").json()
        assert ov["total_cost_usd"] > 0
        assert ov["active_incidents"] == 1
        assert len(ov["service_health"]) == 11
        assert len(ov["cost_series"]) > 0
        assert len(ov["traffic_series"]) > 0
        assert len(ov["compute_series"]) > 0

        costs = client.get(f"/api/v1/telemetry/costs?simulation_run_id={run_id}").json()
        assert costs["total_cost_usd"] > 0
        assert costs["estimated_monthly_projection_usd"] > 0
        assert "compute_vcpu_per_hour_usd" in costs["pricing_assumptions"]
        assert len(costs["service_breakdown"]) > 0

        deps = client.get(f"/api/v1/telemetry/deployments?simulation_run_id={run_id}").json()
        assert len(deps) > 0
        assert "commit_message" in deps[0]

        ctx = client.get(f"/api/v1/incidents/{incident.id}/context").json()
        assert len(ctx["related_metrics"]) > 0
        assert len(ctx["related_logs"]) > 0
        assert len(ctx["related_db_queries"]) > 0
        assert len(ctx["related_deployments"]) > 0
