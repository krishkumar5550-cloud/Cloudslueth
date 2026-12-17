from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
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
from app.remediation.actions import PreconditionFailedError
from app.remediation.engine import (
    DuplicateExecutionError,
    InvalidActorError,
    approve_proposal,
    execute_proposal,
)
from app.remediation.proposal_engine import create_proposal_from_investigation

SIMULATOR_DIR = Path(__file__).resolve().parents[2] / "simulator"
_sim_app_dir = str(SIMULATOR_DIR / "app")
if _sim_app_dir not in _backend_app.__path__:
    _backend_app.__path__.append(_sim_app_dir)

from app.config import IncidentConfig, ScenarioType, SimulationConfig  # noqa: E402
from app.generator import generate_dataset, persist_dataset  # noqa: E402


class _AuditMockLLM:
    def __init__(self) -> None:
        self._step = 0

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
                tool_calls=[ToolCallRequest("c1", "metrics_and_cost_analyzer", args)]
            )
        refs = []
        for msg in messages:
            if msg.get("role") == "tool":
                refs.extend(json.loads(msg["content"]).get("evidence_refs", []))
        return LLMTurnResult(
            tool_calls=[],
            final_content=json.dumps(
                {
                    "observed_anomaly": "Cache hit rate drop on catalog-api.",
                    "historical_baseline": "92% cache hit rate.",
                    "likely_root_cause": "Cache configuration disabled in catalog-api.",
                    "insufficient_evidence": False,
                    "conflicts_detected": False,
                    "facts": [{"statement": "FACT: Cache hit dropped.", "evidence_source_ids": refs[:1]}],
                    "hypotheses": [
                        {
                            "statement": "HYPOTHESIS: Cache disabled.",
                            "kind": "primary",
                            "is_supported": True,
                            "supporting_source_ids": refs[:1],
                        }
                    ],
                    "alternative_explanations": ["Redis flush."],
                    "recommended_next_step": "Restore cache configuration.",
                    "evidence_source_ids": refs,
                }
            ),
        )


def _make_session_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def _seed_proposal(session: Session):
    ds = generate_dataset(
        SimulationConfig(
            name="rem-audit",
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
    run_id = persist_dataset(session, ds)
    AnomalyDetectionEngine().run(session, run_id)
    incident = session.execute(
        select(DetectedIncident).where(DetectedIncident.simulation_run_id == run_id)
    ).scalars().first()
    assert incident is not None
    inv = InvestigationOrchestrator(llm_provider=_AuditMockLLM()).investigate_incident(
        session, incident.id
    )
    proposal = create_proposal_from_investigation(session, inv.id)
    return run_id, incident, inv, proposal


def test_concurrent_execution_prevents_double_run(tmp_path: Path) -> None:
    db_file = tmp_path / "concurrent_remed.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    with SessionLocal() as setup_session:
        _, _, _, proposal = _seed_proposal(setup_session)
        approve_proposal(setup_session, proposal.id, approved_by="oncall.alice")
        proposal_id = proposal.id

    def _worker() -> str:
        with SessionLocal() as s:
            try:
                execute_proposal(s, proposal_id, actor="oncall.alice")
                return "succeeded"
            except DuplicateExecutionError:
                return "duplicate_blocked"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: _worker(), range(2)))

    assert outcomes.count("succeeded") == 1
    assert outcomes.count("duplicate_blocked") == 1

    with SessionLocal() as verify_session:
        exec_count = len(
            verify_session.execute(
                select(RemediationExecution).where(
                    RemediationExecution.proposal_id == proposal_id
                )
            ).scalars().all()
        )
        assert exec_count == 1


def test_security_invalid_inputs_replay_and_audit_immutability() -> None:
    SessionLocal = _make_session_factory()
    with SessionLocal() as session:
        _, incident, inv, proposal = _seed_proposal(session)

        app = create_app()
        secured = Settings(DATABASE_URL="sqlite:///:memory:", API_AUTH_KEY="audit-secret")
        app.dependency_overrides[get_db] = lambda: session
        app.dependency_overrides[get_settings] = lambda: secured
        headers = {"X-API-Key": "audit-secret"}

        with TestClient(app) as client:
            # 1. Unauthorized approval & execution
            assert (
                client.post(
                    f"/api/v1/remediation/proposals/{proposal.id}/approve",
                    json={"approved_by": "attacker"},
                ).status_code
                == 401
            )
            assert (
                client.post(
                    f"/api/v1/remediation/proposals/{proposal.id}/execute",
                    json={"actor": "attacker"},
                ).status_code
                == 401
            )

            # 2. Invalid proposal IDs (nonexistent UUID and malformed UUID)
            assert (
                client.post(
                    f"/api/v1/remediation/proposals/{uuid.uuid4()}/approve",
                    headers=headers,
                    json={"approved_by": "oncall.alice"},
                ).status_code
                == 404
            )
            assert (
                client.get(
                    "/api/v1/remediation/proposals/not-a-uuid", headers=headers
                ).status_code
                == 422
            )

            # 3. Invalid user ID (whitespace-only)
            assert (
                client.post(
                    f"/api/v1/remediation/proposals/{proposal.id}/approve",
                    headers=headers,
                    json={"approved_by": "   "},
                ).status_code
                == 422
            )

            # 4. Invalid action payload (unknown action & out-of-range parameter)
            assert (
                client.post(
                    "/api/v1/remediation/proposals",
                    headers=headers,
                    json={"investigation_id": str(inv.id), "action_type": "rm_rf_root"},
                ).status_code
                == 400
            )
            assert (
                client.post(
                    "/api/v1/remediation/proposals",
                    headers=headers,
                    json={
                        "investigation_id": str(inv.id),
                        "action_type": "apply_rate_limiting",
                        "action_parameters": {"rate_limit_rps": -100},
                    },
                ).status_code
                == 400
            )

            # 5. Approve -> Execute -> Replay old execute request (must return 409)
            assert (
                client.post(
                    f"/api/v1/remediation/proposals/{proposal.id}/approve",
                    headers=headers,
                    json={"approved_by": "oncall.alice"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/v1/remediation/proposals/{proposal.id}/execute",
                    headers=headers,
                    json={"actor": "oncall.alice"},
                ).status_code
                == 200
            )
            replay_resp = client.post(
                f"/api/v1/remediation/proposals/{proposal.id}/execute",
                headers=headers,
                json={"actor": "oncall.alice"},
            )
            assert replay_resp.status_code == 409

            # Incident is resolved ONLY after verification passed
            session.refresh(incident)
            assert incident.status == "resolved"

            # 6. Audit records cannot be modified or deleted via API
            assert (
                client.delete(
                    f"/api/v1/remediation/proposals/{proposal.id}/audit",
                    headers=headers,
                ).status_code
                == 405
            )
            assert (
                client.put(
                    f"/api/v1/remediation/proposals/{proposal.id}",
                    headers=headers,
                    json={"status": "pending_approval"},
                ).status_code
                == 405
            )


def test_execution_timeout_precondition_and_db_outage() -> None:
    SessionLocal = _make_session_factory()
    with SessionLocal() as session:
        _, incident, inv, proposal = _seed_proposal(session)

        # 1. Execution timeout marks failed & logs execution_failed
        approve_proposal(session, proposal.id, approved_by="oncall.alice")
        exe_timeout = execute_proposal(
            session,
            proposal.id,
            actor="oncall.alice",
            execution_timeout_seconds=-1.0,  # force immediate timeout
        )
        assert exe_timeout.status == "failed"
        assert "exceeded timeout" in (exe_timeout.error_message or "").lower()
        session.refresh(proposal)
        assert proposal.status == "failed"
        session.refresh(incident)
        assert incident.status == "open"  # NOT prematurely resolved

        # 2. Precondition failure (missing simulator metrics for unknown service)
        proposal2 = create_proposal_from_investigation(
            session, inv.id, action_type_override="apply_rate_limiting"
        )
        proposal2.affected_service = "missing-simulator-service"
        session.commit()
        approve_proposal(session, proposal2.id, approved_by="oncall.alice")
        with pytest.raises(PreconditionFailedError):
            execute_proposal(session, proposal2.id, actor="oncall.alice")

        # 3. Database outage during API call returns sanitized 503
        def _broken_db():
            raise OperationalError("SELECT 1", {}, Exception("db down"))

        app = create_app()
        app.dependency_overrides[get_db] = _broken_db
        with TestClient(app, raise_server_exceptions=False) as client:
            resp = client.get("/api/v1/remediation/proposals")
            assert resp.status_code == 503
            assert "password" not in resp.text.lower()
