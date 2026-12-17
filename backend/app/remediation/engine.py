from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    DetectedIncident,
    RemediationAuditLog,
    RemediationExecution,
    RemediationProposal,
    SimulatorServiceState,
)
from app.remediation.actions import (
    PreconditionFailedError,
    UnknownActionError,
    get_action_definition,
)

logger = logging.getLogger(__name__)


class ProposalNotFoundError(Exception):
    """Raised when a RemediationProposal does not exist."""


class InvalidProposalStateError(Exception):
    """Raised when a proposal transition or execution is invalid for its current status."""


class DuplicateApprovalError(Exception):
    """Raised when attempting to approve a proposal that is already approved/executed."""


class DuplicateExecutionError(Exception):
    """Raised when attempting to execute a proposal that already has an execution record."""


class InvalidActorError(Exception):
    """Raised when an approving, rejecting, or executing user ID is empty or invalid."""


class RemediationTimeoutError(Exception):
    """Raised when remediation execution exceeds its configured timeout."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _validate_actor(actor: str, field_name: str = "actor") -> str:
    cleaned = (actor or "").strip()
    if not cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise InvalidActorError(f"Invalid {field_name}: must be a non-empty printable user identifier.")
    return cleaned


def _get_or_create_sim_state(
    session: Session, simulation_run_id: uuid.UUID, service_name: str
) -> SimulatorServiceState:
    state = session.execute(
        select(SimulatorServiceState).where(
            SimulatorServiceState.simulation_run_id == simulation_run_id,
            SimulatorServiceState.service_name == service_name,
        )
    ).scalars().first()
    if state is None:
        state = SimulatorServiceState(
            simulation_run_id=simulation_run_id,
            service_name=service_name,
        )
        session.add(state)
        session.flush()
    return state


def approve_proposal(
    session: Session,
    proposal_id: uuid.UUID,
    approved_by: str,
) -> RemediationProposal:
    """Record mandatory human approval for a pending remediation proposal."""
    approver = _validate_actor(approved_by, "approved_by")
    proposal = session.get(RemediationProposal, proposal_id)
    if proposal is None:
        raise ProposalNotFoundError(f"Proposal {proposal_id} not found.")

    if proposal.status in ("approved", "executing", "completed"):
        raise DuplicateApprovalError(
            f"Proposal {proposal_id} cannot be approved again (status='{proposal.status}')."
        )
    if proposal.status != "pending_approval":
        raise InvalidProposalStateError(
            f"Proposal {proposal_id} cannot be approved from status='{proposal.status}'."
        )

    now = _utcnow()
    # Atomic conditional update prevents concurrent double-approval races
    res = session.execute(
        update(RemediationProposal)
        .where(
            RemediationProposal.id == proposal_id,
            RemediationProposal.status == "pending_approval",
        )
        .values(
            status="approved",
            approved_by=approver,
            approved_at=now,
            updated_at=now,
        )
    )
    if res.rowcount == 0:
        session.refresh(proposal)
        if proposal.status in ("approved", "executing", "completed"):
            raise DuplicateApprovalError(
                f"Proposal {proposal_id} was already approved concurrently."
            )
        raise InvalidProposalStateError(
            f"Proposal {proposal_id} cannot be approved from status='{proposal.status}'."
        )

    session.add(
        RemediationAuditLog(
            proposal_id=proposal.id,
            event_type="approved",
            actor=approver,
            details={"approved_at": now.isoformat()},
        )
    )
    session.commit()
    session.refresh(proposal)
    logger.info(
        "Remediation proposal %s approved by %s",
        proposal.id,
        approver,
        extra={"operation": "remediation_approved", "status": "approved"},
    )
    return proposal


def reject_proposal(
    session: Session,
    proposal_id: uuid.UUID,
    rejected_by: str,
    reason: str | None = None,
) -> RemediationProposal:
    """Reject a pending remediation proposal so it can never be executed."""
    rejector = _validate_actor(rejected_by, "rejected_by")
    proposal = session.get(RemediationProposal, proposal_id)
    if proposal is None:
        raise ProposalNotFoundError(f"Proposal {proposal_id} not found.")

    if proposal.status != "pending_approval":
        raise InvalidProposalStateError(
            f"Proposal {proposal_id} cannot be rejected from status='{proposal.status}'."
        )

    now = _utcnow()
    res = session.execute(
        update(RemediationProposal)
        .where(
            RemediationProposal.id == proposal_id,
            RemediationProposal.status == "pending_approval",
        )
        .values(
            status="rejected",
            rejected_by=rejector,
            rejected_at=now,
            rejection_reason=reason,
            updated_at=now,
        )
    )
    if res.rowcount == 0:
        session.refresh(proposal)
        raise InvalidProposalStateError(
            f"Proposal {proposal_id} cannot be rejected from status='{proposal.status}'."
        )

    session.add(
        RemediationAuditLog(
            proposal_id=proposal.id,
            event_type="rejected",
            actor=rejector,
            details={"rejected_at": now.isoformat(), "reason": reason},
        )
    )
    session.commit()
    session.refresh(proposal)
    logger.info(
        "Remediation proposal %s rejected by %s",
        proposal.id,
        rejector,
        extra={"operation": "remediation_rejected", "status": "rejected"},
    )
    return proposal


def execute_proposal(
    session: Session,
    proposal_id: uuid.UUID,
    actor: str,
    recovery_buckets: int = 3,
    skip_recovery_writes: bool = False,
    execution_timeout_seconds: float = 10.0,
) -> RemediationExecution:
    """Execute an approved, allowlisted remediation action strictly on the local simulator."""
    exec_actor = _validate_actor(actor, "actor")
    proposal = session.get(RemediationProposal, proposal_id)
    if proposal is None:
        raise ProposalNotFoundError(f"Proposal {proposal_id} not found.")

    # Hard human-approval gate
    if proposal.status == "rejected":
        raise InvalidProposalStateError("Rejected proposals cannot be executed.")
    if proposal.status == "pending_approval":
        raise InvalidProposalStateError(
            "Proposal requires human approval before execution."
        )

    existing_exec = session.execute(
        select(RemediationExecution).where(
            RemediationExecution.proposal_id == proposal.id
        )
    ).scalars().first()
    if existing_exec is not None or proposal.status in ("executing", "completed"):
        raise DuplicateExecutionError(
            f"Proposal {proposal_id} has already been executed (status='{proposal.status}')."
        )

    if proposal.status != "approved":
        raise InvalidProposalStateError(
            f"Proposal {proposal_id} is not in 'approved' state (status='{proposal.status}')."
        )

    # Validate allowlisted action and parameters before claiming execution
    action_def = get_action_definition(proposal.action_type)
    try:
        validated_params = action_def.params_schema.model_validate(proposal.action_parameters)
    except ValidationError as exc:
        raise InvalidProposalStateError(f"Malformed action parameters: {exc}") from exc

    action_def.precondition(
        session, proposal.simulation_run_id, proposal.affected_service, validated_params
    )

    incident = session.get(DetectedIncident, proposal.incident_id)
    if incident is None:
        raise InvalidProposalStateError(f"Related incident {proposal.incident_id} not found.")

    now = _utcnow()
    # Atomic claim BEFORE creating SimulatorServiceState so concurrent callers never race
    claimed = session.execute(
        update(RemediationProposal)
        .where(
            RemediationProposal.id == proposal.id,
            RemediationProposal.status == "approved",
        )
        .values(status="executing", updated_at=now)
    )
    if claimed.rowcount == 0:
        session.rollback()
        raise DuplicateExecutionError(
            f"Proposal {proposal_id} was already claimed by a concurrent execution."
        )

    sim_state = _get_or_create_sim_state(
        session, proposal.simulation_run_id, proposal.affected_service
    )
    before_state = sim_state.snapshot()

    execution = RemediationExecution(
        proposal_id=proposal.id,
        simulation_run_id=proposal.simulation_run_id,
        action_type=proposal.action_type,
        status="executing",
        before_state=before_state,
        started_at=now,
    )
    session.add(execution)
    session.add(
        RemediationAuditLog(
            proposal_id=proposal.id,
            event_type="execution_started",
            actor=exec_actor,
            details={"action_type": proposal.action_type, "before_state": before_state},
        )
    )
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise DuplicateExecutionError(
            f"Proposal {proposal_id} already has an execution record."
        ) from exc

    recovery_start = _ensure_utc(incident.end_time) + timedelta(minutes=15)
    t_start = time.perf_counter()

    try:
        if not skip_recovery_writes:
            action_def.execute(
                session,
                proposal.simulation_run_id,
                proposal.affected_service,
                sim_state,
                incident,
                validated_params,
                recovery_start,
                recovery_buckets,
            )

        elapsed = time.perf_counter() - t_start
        if elapsed > execution_timeout_seconds:
            raise RemediationTimeoutError(
                f"Remediation action '{proposal.action_type}' exceeded timeout of {execution_timeout_seconds}s."
            )

        session.flush()
        after_state = sim_state.snapshot()

        verification = action_def.verify(
            session,
            proposal.simulation_run_id,
            proposal.affected_service,
            incident,
            recovery_start,
            recovery_buckets,
        )

        done_at = _utcnow()
        execution.after_state = after_state
        execution.verification_result = verification
        execution.completed_at = done_at
        proposal.updated_at = done_at

        if verification.get("recovered"):
            execution.status = "succeeded"
            proposal.status = "completed"
            # Incident is marked resolved ONLY after verification succeeds
            incident.status = "resolved"
            session.add(
                RemediationAuditLog(
                    proposal_id=proposal.id,
                    event_type="execution_succeeded",
                    actor=exec_actor,
                    details={"after_state": after_state},
                )
            )
            session.add(
                RemediationAuditLog(
                    proposal_id=proposal.id,
                    event_type="verification_passed",
                    actor="cloudsleuth-verifier",
                    details=verification,
                )
            )
        else:
            execution.status = "verification_failed"
            proposal.status = "verification_failed"
            session.add(
                RemediationAuditLog(
                    proposal_id=proposal.id,
                    event_type="verification_failed",
                    actor="cloudsleuth-verifier",
                    details=verification,
                )
            )

        session.commit()
        session.refresh(execution)
        return execution

    except Exception as exc:
        session.rollback()
        logger.exception("Remediation execution failed for proposal %s", proposal_id)
        done_at = _utcnow()
        try:
            prop = session.get(RemediationProposal, proposal_id)
            exe = session.get(RemediationExecution, execution.id)
            if prop is not None:
                prop.status = "failed"
                prop.updated_at = done_at
            if exe is not None:
                exe.status = "failed"
                exe.error_message = (
                    str(exc)
                    if isinstance(exc, RemediationTimeoutError)
                    else f"Execution error: {type(exc).__name__}"
                )
                exe.completed_at = done_at
            session.add(
                RemediationAuditLog(
                    proposal_id=proposal_id,
                    event_type="execution_failed",
                    actor=exec_actor,
                    details={"error_type": type(exc).__name__},
                )
            )
            session.commit()
            if exe is not None:
                session.refresh(exe)
                return exe
        except Exception:
            session.rollback()
        raise
