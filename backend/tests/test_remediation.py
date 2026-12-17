from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app as _backend_app
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.models import (
    DetectedIncident,
    RemediationAuditLog,
    RemediationExecution,
    RemediationProposal,
)
from app.db.session import get_db
from app.detection.engine import AnomalyDetectionEngine
from app.investigation.llm_client import LLMTurnResult, ToolCallRequest
from app.investigation.orchestrator import InvestigationOrchestrator
from app.main import create_app
from app.remediation.actions import UnknownActionError
from app.remediation.engine import (
    DuplicateApprovalError,
    DuplicateExecutionError,
    InvalidProposalStateError,
    approve_proposal,
    execute_proposal,
    reject_proposal,
)
from app.remediation.proposal_engine import (
    DuplicateProposalError,
    create_proposal_from_investigation,
)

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


class _SimpleMockLLM:
    def __init__(self, scenario: ScenarioType) -> None:
        self._step = 0
        self._scenario = scenario

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_name(self) -> str:
        return "mock-v1"

    def complete_turn(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMTurnResult:
        if self._step == 0:
            self._step += 1
            ctx = json.loads(messages[1]["content"])
            args = {
                "simulation_run_id": ctx["simulation_run_id"],
                "service_name": ctx["affected_service"],
                "start_time": ctx["suggested_query_window_start"],
                "end_time": ctx["suggested_query_window_end"],
            }
            return LLMTurnResult(
                tool_calls=[
                    ToolCallRequest("c1", "metrics_and_cost_analyzer", args),
                    ToolCallRequest("c2", "log_analyzer", args),
                ]
            )

        refs: list[str] = []
        for msg in messages:
            if msg.get("role") == "tool":
                refs.extend(json.loads(msg["content"]).get("evidence_refs", []))

        causes = {
            ScenarioType.MISSING_CACHE_CONFIG: "Cache configuration disabled in catalog-api.",
            ScenarioType.EXCESSIVE_RETRY_BEHAVIOR: "Excessive retry loop in orders-api.",
            ScenarioType.RUNAWAY_BACKGROUND_JOB: "Runaway background job in billing-reconciler.",
            ScenarioType.GRADUAL_MEMORY_GROWTH: "Gradual memory leak in checkout-api.",
            ScenarioType.ABNORMAL_INCOMING_TRAFFIC: "Abnormal external traffic burst on api-gateway.",
        }
        return LLMTurnResult(
            tool_calls=[],
            final_content=json.dumps(
                {
                    "observed_anomaly": f"Observed {self._scenario.value}.",
                    "historical_baseline": "Normal baseline.",
                    "likely_root_cause": causes[self._scenario],
                    "insufficient_evidence": False,
                    "conflicts_detected": False,
                    "facts": [{"statement": "FACT: Confirmed deviation.", "evidence_source_ids": refs[:1]}],
                    "hypotheses": [
                        {
                            "statement": f"HYPOTHESIS: {causes[self._scenario]}",
                            "kind": "primary",
                            "is_supported": True,
                            "supporting_source_ids": refs[:1],
                        }
                    ],
                    "alternative_explanations": ["Upstream dependency shift."],
                    "recommended_next_step": causes[self._scenario],
                    "evidence_source_ids": refs,
                }
            ),
        )


def _seed_completed_investigation(session: Session, scenario: ScenarioType):
    ds = generate_dataset(
        SimulationConfig(
            name=f"rem-{scenario.value}",
            seed=42,
            days=4,
            incidents=(IncidentConfig(scenario, start_offset_hours=36.0, duration_hours=10.0),),
        )
    )
    run_id = persist_dataset(session, ds)
    AnomalyDetectionEngine().run(session, run_id)
    incident = session.execute(
        select(DetectedIncident).where(DetectedIncident.simulation_run_id == run_id)
    ).scalars().first()
    assert incident is not None
    inv = InvestigationOrchestrator(llm_provider=_SimpleMockLLM(scenario)).investigate_incident(
        session, incident.id
    )
    assert inv.status == "completed"
    return run_id, incident, inv


@pytest.mark.parametrize(
    "scenario_type,expected_action",
    [
        (ScenarioType.MISSING_CACHE_CONFIG, "restore_cache_config"),
        (ScenarioType.EXCESSIVE_RETRY_BEHAVIOR, "apply_retry_policy"),
        (ScenarioType.RUNAWAY_BACKGROUND_JOB, "pause_background_job"),
        (ScenarioType.GRADUAL_MEMORY_GROWTH, "restart_simulated_service"),
        (ScenarioType.ABNORMAL_INCOMING_TRAFFIC, "apply_rate_limiting"),
    ],
)
def test_end_to_end_remediation_workflow_all_five_actions(
    sqlite_session: Session, scenario_type: ScenarioType, expected_action: str
) -> None:
    _, _, inv = _seed_completed_investigation(sqlite_session, scenario_type)

    proposal = create_proposal_from_investigation(sqlite_session, inv.id)
    assert proposal.action_type == expected_action
    assert proposal.status == "pending_approval"

    # Cannot execute before approval
    with pytest.raises(InvalidProposalStateError):
        execute_proposal(sqlite_session, proposal.id, actor="oncall.alice")

    # Approve proposal
    approved = approve_proposal(sqlite_session, proposal.id, approved_by="oncall.alice")
    assert approved.status == "approved"
    assert approved.approved_by == "oncall.alice"
    assert approved.approved_at is not None

    # Duplicate approval rejected
    with pytest.raises(DuplicateApprovalError):
        approve_proposal(sqlite_session, proposal.id, approved_by="oncall.bob")

    # Execute and verify recovery
    execution = execute_proposal(sqlite_session, proposal.id, actor="oncall.alice")
    assert execution.status == "succeeded"
    assert execution.after_state is not None
    assert execution.verification_result is not None
    assert execution.verification_result["recovered"] is True

    sqlite_session.refresh(proposal)
    assert proposal.status == "completed"

    # Duplicate execution rejected
    with pytest.raises(DuplicateExecutionError):
        execute_proposal(sqlite_session, proposal.id, actor="oncall.alice")

    # Verify audit trail events
    events = [
        row.event_type
        for row in sqlite_session.execute(
            select(RemediationAuditLog)
            .where(RemediationAuditLog.proposal_id == proposal.id)
            .order_by(RemediationAuditLog.created_at.asc())
        ).scalars().all()
    ]
    assert events == [
        "proposal_created",
        "approved",
        "execution_started",
        "execution_succeeded",
        "verification_passed",
    ]


def test_rejection_unknown_action_and_verification_failed(sqlite_session: Session) -> None:
    _, _, inv = _seed_completed_investigation(sqlite_session, ScenarioType.MISSING_CACHE_CONFIG)

    # Unknown action rejected
    with pytest.raises(UnknownActionError):
        create_proposal_from_investigation(
            sqlite_session, inv.id, action_type_override="delete_production_db"
        )

    # Rejection blocks execution permanently
    proposal = create_proposal_from_investigation(sqlite_session, inv.id)
    rejected = reject_proposal(
        sqlite_session, proposal.id, rejected_by="lead.bob", reason="Need change window"
    )
    assert rejected.status == "rejected"
    assert rejected.rejected_by == "lead.bob"
    with pytest.raises(InvalidProposalStateError):
        execute_proposal(sqlite_session, proposal.id, actor="lead.bob")

    # Duplicate proposal for same investigation+action rejected
    with pytest.raises(DuplicateProposalError):
        create_proposal_from_investigation(sqlite_session, inv.id)

    # Verification failure when no fresh recovered metrics exist
    proposal2 = create_proposal_from_investigation(
        sqlite_session, inv.id, action_type_override="restart_simulated_service"
    )
    inc = sqlite_session.get(DetectedIncident, proposal2.incident_id)
    assert inc is not None
    # Shift incident end_time past simulation end so skip_recovery_writes yields zero recovery rows
    inc.end_time = inc.end_time.replace(year=2027)
    sqlite_session.commit()

    approve_proposal(sqlite_session, proposal2.id, approved_by="oncall.alice")
    exe = execute_proposal(
        sqlite_session, proposal2.id, actor="oncall.alice", skip_recovery_writes=True
    )
    assert exe.status == "verification_failed"
    sqlite_session.refresh(proposal2)
    assert proposal2.status == "verification_failed"


def test_remediation_api_endpoints_and_authorization(sqlite_session: Session) -> None:
    _, _, inv = _seed_completed_investigation(sqlite_session, ScenarioType.MISSING_CACHE_CONFIG)

    app = create_app()
    secured = Settings(DATABASE_URL="sqlite:///:memory:", API_AUTH_KEY="remed-secret")
    app.dependency_overrides[get_db] = lambda: sqlite_session
    app.dependency_overrides[get_settings] = lambda: secured

    headers = {"X-API-Key": "remed-secret"}

    with TestClient(app) as client:
        # List allowlisted actions
        acts = client.get("/api/v1/remediation/actions", headers=headers)
        assert acts.status_code == 200
        assert len(acts.json()) == 5

        # Unauthorized proposal creation rejected
        unauth = client.post(
            "/api/v1/remediation/proposals",
            json={"investigation_id": str(inv.id)},
        )
        assert unauth.status_code == 401

        # Create -> Approve -> Execute via API
        create_resp = client.post(
            "/api/v1/remediation/proposals",
            headers=headers,
            json={"investigation_id": str(inv.id)},
        )
        assert create_resp.status_code == 201
        pid = create_resp.json()["id"]

        # Execute before approval -> 409
        premature = client.post(
            f"/api/v1/remediation/proposals/{pid}/execute",
            headers=headers,
            json={"actor": "oncall.alice"},
        )
        assert premature.status_code == 409

        # Approve -> 200
        app_resp = client.post(
            f"/api/v1/remediation/proposals/{pid}/approve",
            headers=headers,
            json={"approved_by": "oncall.alice"},
        )
        assert app_resp.status_code == 200
        assert app_resp.json()["status"] == "approved"

        # Execute -> 200
        exec_resp = client.post(
            f"/api/v1/remediation/proposals/{pid}/execute",
            headers=headers,
            json={"actor": "oncall.alice"},
        )
        assert exec_resp.status_code == 200
        assert exec_resp.json()["status"] == "succeeded"

        # Detail & audit log
        detail = client.get(f"/api/v1/remediation/proposals/{pid}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["status"] == "completed"
        assert len(detail.json()["audit_logs"]) == 5


def test_remediation_safety_static_check() -> None:
    rem_dir = Path(__file__).resolve().parents[1] / "app" / "remediation"
    for py_file in rem_dir.glob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "subprocess" not in content
        assert "os.system" not in content
        assert "eval(" not in content
        assert "GroundTruthIncident" not in content
