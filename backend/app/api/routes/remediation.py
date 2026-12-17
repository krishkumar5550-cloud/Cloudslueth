import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedPrincipal, require_permission
from app.core.permissions import (
    DASHBOARD_READ,
    REMEDIATION_APPROVE,
    REMEDIATION_EXECUTE,
    REMEDIATION_PROPOSE,
)
from app.db.models import RemediationAuditLog, RemediationExecution, RemediationProposal
from app.db.session import get_db
from app.remediation.actions import (
    ALLOWLISTED_ACTIONS,
    PreconditionFailedError,
    UnknownActionError,
)
from app.remediation.engine import (
    DuplicateApprovalError,
    DuplicateExecutionError,
    InvalidActorError,
    InvalidProposalStateError,
    ProposalNotFoundError,
    approve_proposal,
    execute_proposal,
    reject_proposal,
)
from app.remediation.proposal_engine import (
    DuplicateProposalError,
    InvestigationNotFoundError,
    ProposalNotEligibleError,
    create_proposal_from_investigation,
)

router = APIRouter(prefix="/remediation", tags=["remediation"])


class CreateProposalRequest(BaseModel):
    investigation_id: uuid.UUID
    created_by: str = Field(default="cloudsleuth-proposal-engine", min_length=1, max_length=120)
    action_type: str | None = None
    action_parameters: dict[str, Any] | None = None


class ApproveProposalRequest(BaseModel):
    approved_by: str | None = Field(default=None, max_length=120)


class RejectProposalRequest(BaseModel):
    rejected_by: str | None = Field(default=None, max_length=120)
    reason: str | None = Field(default=None, max_length=1000)


class ExecuteProposalRequest(BaseModel):
    actor: str | None = Field(default=None, max_length=120)
    recovery_buckets: int = Field(default=3, ge=2, le=12)


class AllowlistedActionOut(BaseModel):
    action_type: str
    display_name: str
    description: str
    expected_result: str
    potential_risks: str
    parameters_schema: dict[str, Any]


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    proposal_id: uuid.UUID
    event_type: str
    actor: str
    details: dict[str, Any]
    created_at: datetime


class ExecutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    proposal_id: uuid.UUID
    simulation_run_id: uuid.UUID
    action_type: str
    status: str
    before_state: dict[str, Any]
    after_state: dict[str, Any] | None
    verification_result: dict[str, Any] | None
    error_message: str | None
    started_at: datetime
    completed_at: datetime | None


class ProposalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    incident_id: uuid.UUID
    investigation_id: uuid.UUID
    simulation_run_id: uuid.UUID
    affected_service: str
    problem_description: str
    action_type: str
    action_parameters: dict[str, Any]
    reason: str
    supporting_evidence: list[str]
    expected_result: str
    potential_risks: str
    confidence_level: str
    confidence_score: float
    status: str
    approved_by: str | None
    approved_at: datetime | None
    rejected_by: str | None
    rejected_at: datetime | None
    rejection_reason: str | None
    created_at: datetime
    updated_at: datetime


class ProposalDetailOut(ProposalOut):
    execution: ExecutionOut | None = None
    audit_logs: list[AuditLogOut] = []


@router.get(
    "/actions",
    response_model=list[AllowlistedActionOut],
    summary="List allowlisted simulator remediation actions",
)
def list_allowlisted_actions(
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> list[AllowlistedActionOut]:
    return [
        AllowlistedActionOut(
            action_type=a.action_type,
            display_name=a.display_name,
            description=a.description,
            expected_result=a.expected_result,
            potential_risks=a.potential_risks,
            parameters_schema=a.params_schema.model_json_schema(),
        )
        for a in ALLOWLISTED_ACTIONS.values()
    ]


@router.post(
    "/proposals",
    response_model=ProposalOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a pending-approval remediation proposal from an investigation",
)
def create_proposal(
    payload: CreateProposalRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(REMEDIATION_PROPOSE)),
) -> ProposalOut:
    creator = (
        f"{principal.email} ({principal.user_id})"
        if principal.user_id is not None
        else payload.created_by
    )
    try:
        proposal = create_proposal_from_investigation(
            session=db,
            investigation_id=payload.investigation_id,
            created_by=creator,
            action_type_override=payload.action_type,
            action_parameters_override=payload.action_parameters,
        )
    except InvestigationNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except UnknownActionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ProposalNotEligibleError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except DuplicateProposalError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return ProposalOut.model_validate(proposal)


@router.get(
    "/proposals",
    response_model=list[ProposalOut],
    summary="List remediation proposals",
)
def list_proposals(
    incident_id: uuid.UUID | None = Query(default=None),
    investigation_id: uuid.UUID | None = Query(default=None),
    simulation_run_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> list[ProposalOut]:
    stmt = select(RemediationProposal).order_by(RemediationProposal.created_at.desc())
    if incident_id is not None:
        stmt = stmt.where(RemediationProposal.incident_id == incident_id)
    if investigation_id is not None:
        stmt = stmt.where(RemediationProposal.investigation_id == investigation_id)
    if simulation_run_id is not None:
        stmt = stmt.where(RemediationProposal.simulation_run_id == simulation_run_id)
    if status_filter is not None:
        stmt = stmt.where(RemediationProposal.status == status_filter)
    stmt = stmt.limit(limit).offset(offset)

    rows = db.execute(stmt).scalars().all()
    return [ProposalOut.model_validate(row) for row in rows]


@router.get(
    "/proposals/{proposal_id}",
    response_model=ProposalDetailOut,
    summary="Retrieve proposal details, execution record, and audit trail",
)
def get_proposal_detail(
    proposal_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> ProposalDetailOut:
    proposal = db.get(RemediationProposal, proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proposal {proposal_id} not found.",
        )

    execution = db.execute(
        select(RemediationExecution).where(RemediationExecution.proposal_id == proposal_id)
    ).scalars().first()
    audit_logs = db.execute(
        select(RemediationAuditLog)
        .where(RemediationAuditLog.proposal_id == proposal_id)
        .order_by(RemediationAuditLog.created_at.asc())
    ).scalars().all()

    data = ProposalOut.model_validate(proposal).model_dump()
    data["execution"] = ExecutionOut.model_validate(execution) if execution else None
    data["audit_logs"] = [AuditLogOut.model_validate(a) for a in audit_logs]
    return ProposalDetailOut(**data)


@router.post(
    "/proposals/{proposal_id}/approve",
    response_model=ProposalOut,
    summary="Approve a pending remediation proposal (human approval required)",
)
def approve_remediation_proposal(
    proposal_id: uuid.UUID,
    payload: ApproveProposalRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(REMEDIATION_APPROVE)),
) -> ProposalOut:
    approver = (
        f"{principal.email} ({principal.user_id})"
        if principal.user_id is not None
        else (payload.approved_by or "")
    )
    try:
        proposal = approve_proposal(db, proposal_id, approved_by=approver)
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidActorError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except (DuplicateApprovalError, InvalidProposalStateError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ProposalOut.model_validate(proposal)


@router.post(
    "/proposals/{proposal_id}/reject",
    response_model=ProposalOut,
    summary="Reject a pending remediation proposal",
)
def reject_remediation_proposal(
    proposal_id: uuid.UUID,
    payload: RejectProposalRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(REMEDIATION_APPROVE)),
) -> ProposalOut:
    rejector = (
        f"{principal.email} ({principal.user_id})"
        if principal.user_id is not None
        else (payload.rejected_by or "")
    )
    try:
        proposal = reject_proposal(
            db, proposal_id, rejected_by=rejector, reason=payload.reason
        )
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidActorError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except InvalidProposalStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ProposalOut.model_validate(proposal)


@router.post(
    "/proposals/{proposal_id}/execute",
    response_model=ExecutionOut,
    summary="Execute an approved remediation action on the local simulator",
)
def execute_remediation_proposal(
    proposal_id: uuid.UUID,
    payload: ExecuteProposalRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(REMEDIATION_EXECUTE)),
) -> ExecutionOut:
    actor = (
        f"{principal.email} ({principal.user_id})"
        if principal.user_id is not None
        else (payload.actor or "")
    )
    try:
        execution = execute_proposal(
            db,
            proposal_id,
            actor=actor,
            recovery_buckets=payload.recovery_buckets,
        )
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except UnknownActionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except (PreconditionFailedError, InvalidActorError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except (InvalidProposalStateError, DuplicateExecutionError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ExecutionOut.model_validate(execution)


@router.get(
    "/proposals/{proposal_id}/audit",
    response_model=list[AuditLogOut],
    summary="Retrieve immutable audit trail for a remediation proposal",
)
def get_proposal_audit(
    proposal_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> list[AuditLogOut]:
    proposal = db.get(RemediationProposal, proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proposal {proposal_id} not found.",
        )
    rows = db.execute(
        select(RemediationAuditLog)
        .where(RemediationAuditLog.proposal_id == proposal_id)
        .order_by(RemediationAuditLog.created_at.asc())
    ).scalars().all()
    return [AuditLogOut.model_validate(row) for row in rows]
