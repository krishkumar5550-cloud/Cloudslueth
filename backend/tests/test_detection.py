from __future__ import annotations

import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.auth import AuthenticatedPrincipal, get_current_principal
from app.core.permissions import ALL_PERMISSIONS
from app.db.base import Base
from app.db.models import AnomalyEvidence, DetectedIncident, DetectionRun
from app.db.session import get_db
from app.detection.config import MetricThresholdConfig
from app.detection.engine import AnomalyDetectionEngine
from app.detection.evaluation import evaluate_detection
from app.detection.statistics import detect_series_anomalies
from app.main import create_app

# Make simulator package importable for end-to-end detection + evaluation tests
import app as backend_app

SIMULATOR_DIR = Path(__file__).resolve().parents[2] / "simulator"
SIMULATOR_APP_DIR = str(SIMULATOR_DIR / "app")
if SIMULATOR_APP_DIR not in backend_app.__path__:
    backend_app.__path__.append(SIMULATOR_APP_DIR)

from app.config import IncidentConfig, ScenarioType, SimulationConfig, default_incident_suite  # noqa: E402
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


def test_causal_baseline_ignores_future_and_handles_missing_and_single_spike() -> None:
    cfg = MetricThresholdConfig(
        metric_name="cpu_utilization_pct",
        metric_category="compute",
        direction="high",
        lookback_hours=6.0,
        min_baseline_samples=6,
        z_threshold=3.5,
        min_pct_change=30.0,
        min_abs_delta=15.0,
        mad_floor=1.0,
        min_consecutive_points=2,
    )
    base_ts = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)

    # 8 normal points, 1 single isolated spike (should NOT trigger), 1 missing (None),
    # then 2 consecutive spikes (SHOULD trigger), followed by a huge future spike.
    series_a = [
        (base_ts + timedelta(minutes=15 * i), 20.0 + (i % 2))
        for i in range(8)
    ] + [
        (base_ts + timedelta(minutes=15 * 8), 85.0),   # isolated spike
        (base_ts + timedelta(minutes=15 * 9), 21.0),   # recovery
        (base_ts + timedelta(minutes=15 * 10), None),  # missing data
        (base_ts + timedelta(minutes=15 * 11), float("nan")),  # NaN data
        (base_ts + timedelta(minutes=15 * 12), 88.0),  # persistent spike #1
        (base_ts + timedelta(minutes=15 * 13), 90.0),  # persistent spike #2
        (base_ts + timedelta(minutes=15 * 14), 999.0), # future point
    ]
    series_b = series_a[:-1] + [(base_ts + timedelta(minutes=15 * 14), 20.0)]

    anomalies_a = detect_series_anomalies("api-gateway", series_a, cfg)
    anomalies_b = detect_series_anomalies("api-gateway", series_b, cfg)

    # First two persistent spikes must be identical regardless of future point
    assert len(anomalies_a) == 3  # 12, 13, 14
    assert len(anomalies_b) == 2  # 12, 13
    assert anomalies_a[0] == anomalies_b[0]
    assert anomalies_a[1] == anomalies_b[1]
    # Isolated spike at index 8 was suppressed
    assert all(pt.timestamp != base_ts + timedelta(minutes=15 * 8) for pt in anomalies_b)


def test_control_dataset_has_zero_false_positives(sqlite_session: Session) -> None:
    ds = generate_dataset(
        SimulationConfig(name="control-14d", seed=42, days=14, is_control=True)
    )
    run_id = persist_dataset(sqlite_session, ds)

    summary = AnomalyDetectionEngine().run(sqlite_session, run_id)
    report = evaluate_detection(sqlite_session, run_id)

    assert summary.incidents_detected == 0
    assert report.true_positives == 0
    assert report.false_positives == 0
    assert report.false_positive_rate == 0.0
    assert report.precision == 1.0
    assert report.recall == 1.0


@pytest.mark.parametrize(
    "scenario_type",
    [
        ScenarioType.MISSING_CACHE_CONFIG,
        ScenarioType.EXCESSIVE_RETRY_BEHAVIOR,
        ScenarioType.RUNAWAY_BACKGROUND_JOB,
        ScenarioType.GRADUAL_MEMORY_GROWTH,
        ScenarioType.ABNORMAL_INCOMING_TRAFFIC,
    ],
)
def test_detects_each_injected_scenario(
    sqlite_session: Session, scenario_type: ScenarioType
) -> None:
    inc = IncidentConfig(
        scenario_type=scenario_type,
        start_offset_hours=36.0,
        duration_hours=12.0,
    )
    ds = generate_dataset(
        SimulationConfig(
            name=f"single-{scenario_type.value}",
            seed=101,
            days=4,
            is_control=False,
            incidents=(inc,),
        )
    )
    run_id = persist_dataset(sqlite_session, ds)

    summary = AnomalyDetectionEngine().run(sqlite_session, run_id)
    report = evaluate_detection(sqlite_session, run_id)

    assert summary.incidents_detected >= 1
    assert summary.evidence_count >= 2
    assert report.recall == 1.0
    assert scenario_type.value in report.matched_scenarios
    assert report.mean_detection_latency_minutes is not None
    assert scenario_type.value in report.per_scenario_latency_minutes


def test_mixed_14d_incident_dataset_and_api_endpoints(sqlite_session: Session) -> None:
    ds = generate_dataset(
        SimulationConfig(
            name="mixed-14d",
            seed=42,
            days=14,
            is_control=False,
            incidents=tuple(default_incident_suite()),
        )
    )
    run_id = persist_dataset(sqlite_session, ds)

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
        run_resp = client.post(
            "/api/v1/detection/run",
            json={"simulation_run_id": str(run_id), "replace_existing": True},
        )
        assert run_resp.status_code == 200
        run_body = run_resp.json()
        assert run_body["incidents_detected"] >= 5
        assert run_body["evidence_count"] > 0

        list_resp = client.get(f"/api/v1/incidents?simulation_run_id={run_id}")
        assert list_resp.status_code == 200
        incidents = list_resp.json()
        assert len(incidents) == run_body["incidents_detected"]

        first_id = incidents[0]["id"]
        detail_resp = client.get(f"/api/v1/incidents/{first_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["trigger_reason"]
        assert detail["severity"] in {"low", "medium", "high", "critical"}

        ev_resp = client.get(f"/api/v1/incidents/{first_id}/evidence")
        assert ev_resp.status_code == 200
        evidence = ev_resp.json()
        assert len(evidence) >= 2
        assert "baseline_median" in evidence[0]
        assert "observed_value" in evidence[0]
        assert "explanation" in evidence[0]

    report = evaluate_detection(sqlite_session, run_id)
    assert report.recall >= 0.8
    assert report.f1 >= 0.7
    assert report.false_positive_rate < 0.05

    # Verify DB persistence counts
    assert sqlite_session.scalar(select(func.count(DetectionRun.id))) == 1
    assert sqlite_session.scalar(select(func.count(DetectedIncident.id))) == len(incidents)
    assert sqlite_session.scalar(select(func.count(AnomalyEvidence.id))) == run_body["evidence_count"]
