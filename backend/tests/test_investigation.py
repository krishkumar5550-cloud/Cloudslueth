from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.investigations import get_orchestrator
from app.core.auth import AuthenticatedPrincipal, get_current_principal
from app.core.config import Settings
from app.core.permissions import ALL_PERMISSIONS
from app.db.base import Base
from app.db.models import (
    DetectedIncident,
    Investigation,
    InvestigationEvidence,
    InvestigationHypothesis,
    InvestigationReport,
    InvestigationToolExecution,
    SimulationRun,
)
from app.db.session import get_db
from app.detection.engine import AnomalyDetectionEngine
from app.investigation.confidence import INSUFFICIENT_EVIDENCE_MESSAGE, assess_confidence
from app.investigation.llm_client import (
    LLMTurnResult,
    OpenAICompatibleLLMProvider,
    ProviderUnavailableError,
    ToolCallRequest,
)
from app.investigation.orchestrator import (
    DuplicateInvestigationError,
    InvestigationInterruptedError,
    InvestigationOrchestrator,
)
from app.investigation.tools import (
    DeploymentCommitToolArgs,
    EvidenceRecord,
    LogAnalyzerToolArgs,
    MetricsCostToolArgs,
    ToolTimeoutError,
    deployment_and_commit_analyzer,
    execute_validated_tool,
    log_analyzer,
    metrics_and_cost_analyzer,
)
from app.main import create_app

import app as _backend_app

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


def _seed_cache_incident(session: Session) -> tuple[uuid.UUID, DetectedIncident]:
    ds = generate_dataset(
        SimulationConfig(
            name="inv-test-cache",
            seed=42,
            days=4,
            incidents=(
                IncidentConfig(
                    scenario_type=ScenarioType.MISSING_CACHE_CONFIG,
                    start_offset_hours=36.0,
                    duration_hours=10.0,
                ),
            ),
        )
    )
    run_id = persist_dataset(session, ds)
    AnomalyDetectionEngine().run(session, run_id)
    incident = session.execute(
        select(DetectedIncident).where(
            DetectedIncident.simulation_run_id == run_id,
            DetectedIncident.service_name == "catalog-api",
        )
    ).scalars().first()
    assert incident is not None
    return run_id, incident


class ScriptedMockLLMProvider:
    """Deterministic mock LLMProvider for testing tool calling and structured outputs."""

    def __init__(self, turns: list[LLMTurnResult]) -> None:
        self._turns = list(turns)
        self._idx = 0

    @property
    def provider_name(self) -> str:
        return "mock-llm"

    @property
    def model_name(self) -> str:
        return "mock-model-v1"

    def complete_turn(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMTurnResult:
        if self._idx >= len(self._turns):
            raise AssertionError("ScriptedMockLLMProvider ran out of scripted turns")
        result = self._turns[self._idx]
        self._idx += 1
        return result


def test_read_only_tools_and_argument_validation(sqlite_session: Session) -> None:
    run_id, incident = _seed_cache_incident(sqlite_session)
    w_start = incident.start_time - timedelta(minutes=30)
    w_end = incident.end_time + timedelta(minutes=30)

    # Tool A: Metrics & Cost
    out_a = metrics_and_cost_analyzer(
        sqlite_session,
        MetricsCostToolArgs(
            simulation_run_id=run_id,
            service_name="catalog-api",
            start_time=w_start,
            end_time=w_end,
        ),
    )
    assert out_a.data["incident_metric_count"] > 0
    assert out_a.data["baseline_metric_count"] > 0
    assert any(e.source_ref.startswith("infrastructure_metrics:") for e in out_a.evidence)

    # Tool B: Logs & DB Queries
    out_b = log_analyzer(
        sqlite_session,
        LogAnalyzerToolArgs(
            simulation_run_id=run_id,
            service_name="catalog-api",
            start_time=w_start,
            end_time=w_end,
        ),
    )
    assert out_b.data["api_log_count"] > 0
    assert out_b.data["db_query_record_count"] > 0
    assert any(e.source_ref.startswith("api_request_logs:") for e in out_b.evidence)
    assert any(e.source_ref.startswith("database_query_activity:") for e in out_b.evidence)

    # Tool C: Deployments & Commits
    out_c = deployment_and_commit_analyzer(
        sqlite_session,
        DeploymentCommitToolArgs(
            simulation_run_id=run_id,
            service_name="catalog-api",
            start_time=w_start,
            end_time=w_end,
            lookback_hours=4.0,
        ),
    )
    assert out_c.data["deployment_count"] >= 1
    assert out_c.data["commit_count"] >= 1
    assert any(e.source_ref.startswith("deployment_records:") for e in out_c.evidence)
    assert any(e.source_ref.startswith("developer_commits:") for e in out_c.evidence)

    # Invalid arguments rejected cleanly
    out_bad, status_bad, _, err_bad = execute_validated_tool(
        sqlite_session,
        "metrics_and_cost_analyzer",
        {
            "simulation_run_id": str(run_id),
            "service_name": "catalog-api",
            "start_time": w_end.isoformat(),
            "end_time": w_start.isoformat(),  # end < start
        },
    )
    assert out_bad is None
    assert status_bad == "validation_error"
    assert err_bad is not None

    # Unknown tool rejected
    out_unk, status_unk, _, _ = execute_validated_tool(sqlite_session, "drop_tables", {})
    assert out_unk is None
    assert status_unk == "validation_error"


def test_tool_timeout_handling(sqlite_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id, incident = _seed_cache_incident(sqlite_session)

    def _slow_tool(session, args):
        raise ToolTimeoutError("Simulated tool timeout")

    monkeypatch.setitem(
        __import__("app.investigation.tools", fromlist=["TOOL_SPECS"]).TOOL_SPECS,
        "log_analyzer",
        (LogAnalyzerToolArgs, _slow_tool, "slow"),
    )

    out, status_str, _, err = execute_validated_tool(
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
    assert status_str == "timed_out"
    assert "timeout" in (err or "").lower()


def test_full_investigation_workflow_and_evidence_traceability(sqlite_session: Session) -> None:
    run_id, incident = _seed_cache_incident(sqlite_session)
    w_start = (incident.start_time - timedelta(minutes=30)).isoformat()
    w_end = (incident.end_time + timedelta(minutes=30)).isoformat()

    # Pre-fetch real refs to test both real citation & hallucinated ref stripping
    real_metrics = metrics_and_cost_analyzer(
        sqlite_session,
        MetricsCostToolArgs(
            simulation_run_id=run_id,
            service_name="catalog-api",
            start_time=incident.start_time - timedelta(minutes=30),
            end_time=incident.end_time + timedelta(minutes=30),
        ),
    )
    real_ref = real_metrics.evidence[0].source_ref

    final_json = {
        "observed_anomaly": "catalog-api cache hit rate dropped to ~4.5% with elevated DB SELECTs.",
        "historical_baseline": "Historical cache hit rate median was ~92.5%.",
        "likely_root_cause": "Recent configuration refactor in catalog-api disabled cache lookup.",
        "insufficient_evidence": False,
        "conflicts_detected": False,
        "facts": [
            {
                "statement": "Cache hit rate dropped sharply while DB query count surged.",
                "evidence_source_ids": [real_ref, "fake_table:999999"],
            }
        ],
        "hypotheses": [
            {
                "statement": "Cache configuration was inadvertently disabled in the preceding deployment.",
                "kind": "primary",
                "is_supported": True,
                "supporting_source_ids": [real_ref],
            },
            {
                "statement": "Upstream Redis eviction spike could also lower hit rate.",
                "kind": "alternative",
                "is_supported": False,
                "supporting_source_ids": [],
            },
        ],
        "alternative_explanations": ["Upstream Redis eviction spike or keyspace flush."],
        "recommended_next_step": "Inspect recent catalog-api cache configuration environment variables.",
        "evidence_source_ids": [real_ref, "nonexistent_table:42"],
    }

    provider = ScriptedMockLLMProvider(
        turns=[
            LLMTurnResult(
                tool_calls=[
                    ToolCallRequest(
                        call_id="c1",
                        tool_name="metrics_and_cost_analyzer",
                        arguments={
                            "simulation_run_id": str(run_id),
                            "service_name": "catalog-api",
                            "start_time": w_start,
                            "end_time": w_end,
                        },
                    ),
                    ToolCallRequest(
                        call_id="c2",
                        tool_name="log_analyzer",
                        arguments={
                            "simulation_run_id": str(run_id),
                            "service_name": "catalog-api",
                            "start_time": w_start,
                            "end_time": w_end,
                        },
                    ),
                    ToolCallRequest(
                        call_id="c3",
                        tool_name="deployment_and_commit_analyzer",
                        arguments={
                            "simulation_run_id": str(run_id),
                            "service_name": "catalog-api",
                            "start_time": w_start,
                            "end_time": w_end,
                        },
                    ),
                ]
            ),
            LLMTurnResult(tool_calls=[], final_content=json.dumps(final_json)),
        ]
    )

    orchestrator = InvestigationOrchestrator(llm_provider=provider)
    inv = orchestrator.investigate_incident(sqlite_session, incident.id)

    assert inv.status == "completed"
    assert sqlite_session.scalar(select(func.count(InvestigationToolExecution.id))) == 3
    assert sqlite_session.scalar(select(func.count(InvestigationEvidence.id))) > 0
    assert sqlite_session.scalar(select(func.count(InvestigationHypothesis.id))) == 2

    report = sqlite_session.execute(
        select(InvestigationReport).where(InvestigationReport.investigation_id == inv.id)
    ).scalars().one()
    assert report.confidence_level == "high"
    assert "fake_table:999999" not in report.evidence_source_ids
    assert "nonexistent_table:42" not in report.evidence_source_ids
    assert real_ref in report.evidence_source_ids
    assert report.structured_report["facts"][0]["statement"].startswith("FACT:")
    assert report.structured_report["hypotheses"][0]["statement"].startswith("HYPOTHESIS:")
    assert len(report.structured_report["alternative_explanations"]) >= 1


def test_insufficient_evidence_when_no_logs_or_deployments_exist(sqlite_session: Session) -> None:
    # Create an isolated SimulationRun and DetectedIncident with NO telemetry/logs/deployments
    sim_run = SimulationRun(
        name="empty-run",
        seed=1,
        is_control=False,
        start_time=datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
        end_time=datetime(2026, 11, 2, 0, 0, tzinfo=timezone.utc),
        interval_minutes=15,
        pricing_assumptions={},
    )
    sqlite_session.add(sim_run)
    sqlite_session.flush()

    inc = DetectedIncident(
        detection_run_id=uuid.uuid4(),
        simulation_run_id=sim_run.id,
        service_name="ghost-service",
        severity="low",
        status="open",
        start_time=datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc),
        end_time=datetime(2026, 11, 1, 13, 0, tzinfo=timezone.utc),
        peak_z_score=3.6,
        correlated_metrics_count=1,
        title="Minor anomaly on ghost-service",
        trigger_reason="Single signal.",
    )
    # Minimal DetectionRun FK row
    from app.db.models import DetectionRun

    drun = DetectionRun(
        id=inc.detection_run_id,
        simulation_run_id=sim_run.id,
        status="completed",
        config_snapshot={},
        incidents_detected=1,
        evidence_count=0,
    )
    sqlite_session.add(drun)
    sqlite_session.add(inc)
    sqlite_session.commit()

    provider = ScriptedMockLLMProvider(
        turns=[
            LLMTurnResult(
                tool_calls=[
                    ToolCallRequest(
                        call_id="c1",
                        tool_name="log_analyzer",
                        arguments={
                            "simulation_run_id": str(sim_run.id),
                            "service_name": "ghost-service",
                            "start_time": inc.start_time.isoformat(),
                            "end_time": inc.end_time.isoformat(),
                        },
                    )
                ]
            ),
            LLMTurnResult(
                tool_calls=[],
                final_content=json.dumps(
                    {
                        "observed_anomaly": "Minor anomaly reported on ghost-service.",
                        "historical_baseline": "No baseline records available.",
                        "likely_root_cause": "Insufficient evidence to determine the root cause.",
                        "insufficient_evidence": True,
                        "conflicts_detected": False,
                        "facts": [],
                        "hypotheses": [],
                        "alternative_explanations": ["Telemetry pipeline gap."],
                        "recommended_next_step": "Verify telemetry collection for ghost-service.",
                        "evidence_source_ids": [],
                    }
                ),
            ),
        ]
    )

    inv = InvestigationOrchestrator(llm_provider=provider).investigate_incident(sqlite_session, inc.id)
    assert inv.status == "insufficient_evidence"

    report = sqlite_session.execute(
        select(InvestigationReport).where(InvestigationReport.investigation_id == inv.id)
    ).scalars().one()
    assert report.likely_root_cause == INSUFFICIENT_EVIDENCE_MESSAGE
    assert report.confidence_level == "insufficient"


def test_confidence_calculation_handles_conflicts_and_missing_deployments() -> None:
    base_ts = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
    items = [
        EvidenceRecord("infrastructure_metrics", "1", "infrastructure_metrics:1", "metric", base_ts, "cpu high", {}),
        EvidenceRecord("api_request_logs", "2", "api_request_logs:2", "api_log", base_ts, "errors", {}),
        EvidenceRecord("deployment_records", "3", "deployment_records:3", "deployment", base_ts - timedelta(minutes=15), "deploy", {}),
    ]

    high_conf = assess_confidence(
        evidence_items=items,
        incident_start_time=base_ts,
        model_marked_insufficient=False,
        conflicts_detected=False,
        alternative_explanations_count=1,
        direct_hypothesis_supported=True,
    )
    assert high_conf.level == "high"
    assert high_conf.score >= 0.75

    conflicted = assess_confidence(
        evidence_items=items[:2],  # no deployment
        incident_start_time=base_ts,
        model_marked_insufficient=False,
        conflicts_detected=True,
        alternative_explanations_count=2,
        direct_hypothesis_supported=False,
    )
    assert conflicted.score < high_conf.score
    assert "conflicting" in conflicted.explanation.lower()


def test_provider_unavailable_invalid_json_interrupted_and_duplicate(sqlite_session: Session) -> None:
    _, incident = _seed_cache_incident(sqlite_session)

    # 1. Provider unavailable (missing API key) -> graceful failed status, no secret leaked
    no_key_settings = Settings(DATABASE_URL="sqlite:///:memory:", LLM_API_KEY=None)
    inv_unavail = InvestigationOrchestrator(
        settings=no_key_settings,
        llm_provider=OpenAICompatibleLLMProvider(no_key_settings),
    ).investigate_incident(sqlite_session, incident.id)
    assert inv_unavail.status == "failed"
    assert "not configured" in (inv_unavail.error_message or "").lower()

    # 2. Invalid AI JSON -> bounded retry then graceful failure
    bad_provider = ScriptedMockLLMProvider(
        turns=[
            LLMTurnResult(tool_calls=[], final_content="not valid json {{{"),
            LLMTurnResult(tool_calls=[], final_content="still invalid json"),
        ]
    )
    inv_bad = InvestigationOrchestrator(llm_provider=bad_provider).investigate_incident(
        sqlite_session, incident.id, force=True
    )
    assert inv_bad.status == "failed"
    assert "schema validation" in (inv_bad.error_message or "").lower()

    # 3. Interrupted investigation -> preserved interrupted status
    class InterruptingProvider:
        provider_name = "mock"
        model_name = "mock"

        def complete_turn(self, messages, tools):
            raise InvestigationInterruptedError("Worker shutdown")

    inv_int = InvestigationOrchestrator(llm_provider=InterruptingProvider()).investigate_incident(
        sqlite_session, incident.id, force=True
    )
    assert inv_int.status == "interrupted"

    # 4. Ground-truth isolation check: investigation modules (except offline evaluation.py) never reference GroundTruthIncident
    inv_dir = Path(__file__).resolve().parents[1] / "app" / "investigation"
    for py_file in inv_dir.glob("*.py"):
        if py_file.name == "evaluation.py":
            continue
        content = py_file.read_text(encoding="utf-8")
        assert "GroundTruthIncident" not in content
        assert "ground_truth_incidents" not in content


def test_investigation_api_endpoints_and_duplicate_conflict(sqlite_session: Session) -> None:
    run_id, incident = _seed_cache_incident(sqlite_session)

    provider = ScriptedMockLLMProvider(
        turns=[
            LLMTurnResult(
                tool_calls=[
                    ToolCallRequest(
                        call_id="c1",
                        tool_name="metrics_and_cost_analyzer",
                        arguments={
                            "simulation_run_id": str(run_id),
                            "service_name": "catalog-api",
                            "start_time": (incident.start_time - timedelta(minutes=30)).isoformat(),
                            "end_time": (incident.end_time + timedelta(minutes=30)).isoformat(),
                        },
                    ),
                    ToolCallRequest(
                        call_id="c2",
                        tool_name="deployment_and_commit_analyzer",
                        arguments={
                            "simulation_run_id": str(run_id),
                            "service_name": "catalog-api",
                            "start_time": (incident.start_time - timedelta(minutes=30)).isoformat(),
                            "end_time": (incident.end_time + timedelta(minutes=30)).isoformat(),
                        },
                    ),
                ]
            ),
            LLMTurnResult(
                tool_calls=[],
                final_content=json.dumps(
                    {
                        "observed_anomaly": "Cache hit rate drop on catalog-api.",
                        "historical_baseline": "92.5% cache hit rate.",
                        "likely_root_cause": "Cache disabled by config refactor.",
                        "insufficient_evidence": False,
                        "conflicts_detected": False,
                        "facts": [{"statement": "FACT: Cache hit rate fell.", "evidence_source_ids": []}],
                        "hypotheses": [
                            {
                                "statement": "HYPOTHESIS: Config refactor disabled cache.",
                                "kind": "primary",
                                "is_supported": True,
                                "supporting_source_ids": [],
                            }
                        ],
                        "alternative_explanations": ["Redis outage"],
                        "recommended_next_step": "Verify cache config.",
                        "evidence_source_ids": [],
                    }
                ),
            ),
        ]
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: sqlite_session
    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        user_id=None,
        email="test@cloudsleuth.local",
        full_name="Test",
        roles=frozenset({"admin"}),
        permissions=frozenset(ALL_PERMISSIONS.keys()),
    )
    app.dependency_overrides[get_orchestrator] = lambda: InvestigationOrchestrator(
        llm_provider=provider
    )

    with TestClient(app) as client:
        # Start investigation
        start_resp = client.post(
            "/api/v1/investigations",
            json={"incident_id": str(incident.id)},
        )
        assert start_resp.status_code == 201
        inv_id = start_resp.json()["id"]

        # Duplicate request rejected with 409 Conflict
        dup_resp = client.post(
            "/api/v1/investigations",
            json={"incident_id": str(incident.id)},
        )
        assert dup_resp.status_code == 409

        # List investigations
        list_resp = client.get(f"/api/v1/investigations?simulation_run_id={run_id}")
        assert list_resp.status_code == 200
        assert len(list_resp.json()) == 1

        # Get status + tool executions
        status_resp = client.get(f"/api/v1/investigations/{inv_id}")
        assert status_resp.status_code == 200
        assert len(status_resp.json()["tool_executions"]) == 2

        # Get report
        report_resp = client.get(f"/api/v1/investigations/{inv_id}/report")
        assert report_resp.status_code == 200
        assert report_resp.json()["affected_service"] == "catalog-api"

        # Get evidence
        ev_resp = client.get(f"/api/v1/investigations/{inv_id}/evidence")
        assert ev_resp.status_code == 200
        assert len(ev_resp.json()) > 0

        # Incident investigation history
        hist_resp = client.get(f"/api/v1/incidents/{incident.id}/investigations")
        assert hist_resp.status_code == 200
        assert len(hist_resp.json()) == 1
