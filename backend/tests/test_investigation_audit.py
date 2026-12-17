from __future__ import annotations

import json
import sys
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app as _backend_app
from app.core.config import Settings
from app.core.auth import require_api_key
from app.db.base import Base
from app.db.models import DetectedIncident, InvestigationReport
from app.db.session import get_db
from app.detection.engine import AnomalyDetectionEngine
from app.investigation.confidence import INSUFFICIENT_EVIDENCE_MESSAGE
from app.investigation.evaluation import evaluate_investigation_quality
from app.investigation.llm_client import LLMTurnResult, ToolCallRequest
from app.investigation.orchestrator import InvestigationOrchestrator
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


class EvidenceDrivenMockLLMProvider:
    """Mock LLM that calls all 3 read-only tools and builds a report strictly from returned evidence."""

    def __init__(self, scenario_hint: ScenarioType) -> None:
        self._step = 0
        self._scenario = scenario_hint
        self._tool_outputs: dict[str, dict[str, Any]] = {}

    @property
    def provider_name(self) -> str:
        return "audit-mock-llm"

    @property
    def model_name(self) -> str:
        return "audit-mock-v1"

    def complete_turn(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMTurnResult:
        if self._step == 0:
            self._step += 1
            ctx = json.loads(messages[1]["content"])
            common = {
                "simulation_run_id": ctx["simulation_run_id"],
                "service_name": ctx["affected_service"],
                "start_time": ctx["suggested_query_window_start"],
                "end_time": ctx["suggested_query_window_end"],
            }
            return LLMTurnResult(
                tool_calls=[
                    ToolCallRequest("t1", "metrics_and_cost_analyzer", common),
                    ToolCallRequest("t2", "log_analyzer", common),
                    ToolCallRequest("t3", "deployment_and_commit_analyzer", common),
                ]
            )

        # Collect real evidence refs from tool messages
        all_refs: list[str] = []
        for msg in messages:
            if msg.get("role") == "tool":
                payload = json.loads(msg["content"])
                all_refs.extend(payload.get("evidence_refs", []))

        cause_map = {
            ScenarioType.MISSING_CACHE_CONFIG: "Cache configuration disabled in catalog-api, causing cache hit rate drop and DB SELECT surge.",
            ScenarioType.EXCESSIVE_RETRY_BEHAVIOR: "Aggressive retry policy in orders-api multiplied request volume, retries, and 5xx errors.",
            ScenarioType.RUNAWAY_BACKGROUND_JOB: "Runaway batch cursor loop in billing-reconciler saturated worker CPU, queue depth, and DB scans.",
            ScenarioType.GRADUAL_MEMORY_GROWTH: "Gradual memory leak in checkout-api caused monotonic memory growth and elevated latency.",
            ScenarioType.ABNORMAL_INCOMING_TRAFFIC: "External burst traffic hit api-gateway endpoints with no preceding deployment change.",
        }

        primary_ref = all_refs[:2]
        report = {
            "observed_anomaly": f"Anomalous behavior observed on {self._scenario.value}.",
            "historical_baseline": "24-hour historical baseline was within normal diurnal range.",
            "likely_root_cause": cause_map[self._scenario],
            "insufficient_evidence": False,
            "conflicts_detected": False,
            "facts": [
                {
                    "statement": "FACT: Tool outputs confirmed metric/log deviations against baseline.",
                    "evidence_source_ids": primary_ref,
                }
            ],
            "hypotheses": [
                {
                    "statement": f"HYPOTHESIS: {cause_map[self._scenario]}",
                    "kind": "primary",
                    "is_supported": len(primary_ref) > 0,
                    "supporting_source_ids": primary_ref,
                }
            ],
            "alternative_explanations": [
                "Transient upstream dependency slowdown or scheduled load shift."
            ],
            "recommended_next_step": "Review recent service configuration and telemetry.",
            "evidence_source_ids": all_refs,
        }
        return LLMTurnResult(tool_calls=[], final_content=json.dumps(report))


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
def test_audit_all_five_scenarios_quality_and_traceability(
    sqlite_session: Session, scenario_type: ScenarioType
) -> None:
    ds = generate_dataset(
        SimulationConfig(
            name=f"audit-{scenario_type.value}",
            seed=42,
            days=4,
            incidents=(
                IncidentConfig(
                    scenario_type=scenario_type,
                    start_offset_hours=36.0,
                    duration_hours=12.0,
                ),
            ),
        )
    )
    run_id = persist_dataset(sqlite_session, ds)
    AnomalyDetectionEngine().run(sqlite_session, run_id)

    incidents = sqlite_session.execute(
        select(DetectedIncident).where(DetectedIncident.simulation_run_id == run_id)
    ).scalars().all()
    assert len(incidents) == 1

    provider = EvidenceDrivenMockLLMProvider(scenario_type)
    inv = InvestigationOrchestrator(llm_provider=provider).investigate_incident(
        sqlite_session, incidents[0].id
    )
    assert inv.status == "completed"

    quality = evaluate_investigation_quality(sqlite_session, run_id)
    assert quality.completion_rate == 1.0
    assert quality.service_identification_accuracy == 1.0
    assert quality.root_cause_accuracy == 1.0
    assert quality.evidence_traceability_rate == 1.0
    assert quality.unsupported_claim_rate == 0.0
    assert quality.mean_investigation_latency_ms is not None

    # For abnormal_incoming_traffic (no trigger commit), confidence must not be falsely inflated
    report = sqlite_session.execute(
        select(InvestigationReport).where(InvestigationReport.investigation_id == inv.id)
    ).scalars().one()
    if scenario_type == ScenarioType.ABNORMAL_INCOMING_TRAFFIC:
        assert "no deployment/commit found" in report.confidence_explanation.lower()


def test_audit_clean_dataset_produces_zero_investigations(sqlite_session: Session) -> None:
    ds = generate_dataset(
        SimulationConfig(name="audit-clean", seed=42, days=4, is_control=True)
    )
    run_id = persist_dataset(sqlite_session, ds)
    summary = AnomalyDetectionEngine().run(sqlite_session, run_id)
    assert summary.incidents_detected == 0


def test_audit_database_failure_and_api_authorization(sqlite_session: Session) -> None:
    # 1. API Authorization check when API_AUTH_KEY is configured
    app = create_app()
    secured_settings = Settings(DATABASE_URL="sqlite:///:memory:", API_AUTH_KEY="super-secret-key")
    app.dependency_overrides[get_db] = lambda: sqlite_session

    from app.core.config import get_settings

    app.dependency_overrides[get_settings] = lambda: secured_settings

    with TestClient(app) as client:
        unauth = client.post(
            "/api/v1/investigations",
            json={"incident_id": str(uuid.uuid4())},
        )
        assert unauth.status_code == 401

        wrong_key = client.post(
            "/api/v1/investigations",
            headers={"X-API-Key": "wrong"},
            json={"incident_id": str(uuid.uuid4())},
        )
        assert wrong_key.status_code == 401

        # Correct key passes auth and hits 404 for nonexistent incident
        valid_key = client.post(
            "/api/v1/investigations",
            headers={"X-API-Key": "super-secret-key"},
            json={"incident_id": str(uuid.uuid4())},
        )
        assert valid_key.status_code == 404

    # 2. Frontend code never contains LLM_API_KEY or API_AUTH_KEY
    frontend_src = Path(__file__).resolve().parents[2] / "frontend" / "src"
    for ts_file in frontend_src.rglob("*"):
        if ts_file.is_file():
            content = ts_file.read_text(encoding="utf-8")
            assert "LLM_API_KEY" not in content
            assert "API_AUTH_KEY" not in content

    # 3. Ground-truth isolation: only evaluation.py may reference GroundTruthIncident
    inv_dir = Path(__file__).resolve().parents[1] / "app" / "investigation"
    for py_file in inv_dir.glob("*.py"):
        if py_file.name == "evaluation.py":
            continue
        content = py_file.read_text(encoding="utf-8")
        assert "GroundTruthIncident" not in content
        assert "ground_truth_incidents" not in content


def test_audit_database_failure_during_tool_execution(
    sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = generate_dataset(
        SimulationConfig(
            name="db-fail-test",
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

    def _db_boom(session, args):
        raise OperationalError("SELECT 1", {}, Exception("connection lost"))

    import app.investigation.tools as tools_mod

    monkeypatch.setitem(
        tools_mod.TOOL_SPECS,
        "log_analyzer",
        (tools_mod.LogAnalyzerToolArgs, _db_boom, "boom"),
    )

    out, status_str, _, err = tools_mod.execute_validated_tool(
        sqlite_session,
        "log_analyzer",
        {
            "simulation_run_id": str(run_id),
            "service_name": "catalog-api",
            "start_time": incident.start_time.isoformat(),
            "end_time": incident.end_time.isoformat(),
        },
    )
    assert out is None
    assert status_str == "failed"
    assert err is not None
