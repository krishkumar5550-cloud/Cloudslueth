import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedPrincipal, require_permission
from app.core.permissions import DASHBOARD_READ, INVESTIGATION_RUN

from app.db.models import (
    Investigation,
    InvestigationEvidence,
    InvestigationReport,
    InvestigationToolExecution,
)
from app.db.session import get_db
from app.investigation.orchestrator import (
    DuplicateInvestigationError,
    IncidentNotFoundError,
    InvestigationOrchestrator,
)

router = APIRouter(prefix="/investigations", tags=["investigations"])


class StartInvestigationRequest(BaseModel):
    incident_id: uuid.UUID
    force: bool = False


class ToolExecutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tool_name: str
    status: str
    duration_ms: float
    arguments_json: dict[str, Any]
    result_summary: str | None
    error_message: str | None
    created_at: datetime


class InvestigationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    incident_id: uuid.UUID
    simulation_run_id: uuid.UUID
    status: str
    provider_name: str
    model_name: str
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class InvestigationDetailOut(InvestigationOut):
    tool_executions: list[ToolExecutionOut]


class InvestigationEvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    investigation_id: uuid.UUID
    source_table: str
    source_record_id: str
    source_ref: str
    evidence_type: str
    timestamp: datetime
    summary: str
    raw_excerpt: dict[str, Any]
    created_at: datetime


class InvestigationReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    investigation_id: uuid.UUID
    incident_id: uuid.UUID
    affected_service: str
    incident_start_time: datetime
    detection_time: datetime
    likely_root_cause: str
    confidence_level: str
    confidence_score: float
    confidence_explanation: str
    estimated_additional_cost_usd: float
    recommended_next_step: str
    investigation_status: str
    evidence_source_ids: list[str]
    structured_report: dict[str, Any]
    created_at: datetime
    updated_at: datetime


def get_orchestrator() -> InvestigationOrchestrator:
    return InvestigationOrchestrator()


@router.post(
    "",
    response_model=InvestigationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Start an AI investigation for a detected incident",
)
def start_investigation(
    payload: StartInvestigationRequest,
    db: Session = Depends(get_db),
    orchestrator: InvestigationOrchestrator = Depends(get_orchestrator),
    _: AuthenticatedPrincipal = Depends(require_permission(INVESTIGATION_RUN)),
) -> InvestigationOut:
    try:
        investigation = orchestrator.investigate_incident(
            session=db,
            incident_id=payload.incident_id,
            force=payload.force,
        )
    except IncidentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DuplicateInvestigationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return InvestigationOut.model_validate(investigation)


@router.get(
    "",
    response_model=list[InvestigationOut],
    summary="List investigations",
)
def list_investigations(
    incident_id: uuid.UUID | None = Query(default=None),
    simulation_run_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> list[InvestigationOut]:
    stmt = select(Investigation).order_by(Investigation.created_at.desc())
    if incident_id is not None:
        stmt = stmt.where(Investigation.incident_id == incident_id)
    if simulation_run_id is not None:
        stmt = stmt.where(Investigation.simulation_run_id == simulation_run_id)
    if status_filter is not None:
        stmt = stmt.where(Investigation.status == status_filter)
    stmt = stmt.limit(limit).offset(offset)

    rows = db.execute(stmt).scalars().all()
    return [InvestigationOut.model_validate(row) for row in rows]


@router.get(
    "/{investigation_id}",
    response_model=InvestigationDetailOut,
    summary="Get investigation status and tool execution history",
)
def get_investigation_status(
    investigation_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> InvestigationDetailOut:
    investigation = db.get(Investigation, investigation_id)
    if investigation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation {investigation_id} not found.",
        )

    tool_rows = db.execute(
        select(InvestigationToolExecution)
        .where(InvestigationToolExecution.investigation_id == investigation_id)
        .order_by(InvestigationToolExecution.created_at.asc())
    ).scalars().all()

    base = InvestigationOut.model_validate(investigation).model_dump()
    base["tool_executions"] = [ToolExecutionOut.model_validate(t) for t in tool_rows]
    return InvestigationDetailOut(**base)


@router.get(
    "/{investigation_id}/report",
    response_model=InvestigationReportOut,
    summary="Get structured investigation report",
)
def get_investigation_report(
    investigation_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> InvestigationReportOut:
    investigation = db.get(Investigation, investigation_id)
    if investigation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation {investigation_id} not found.",
        )

    report = db.execute(
        select(InvestigationReport).where(
            InvestigationReport.investigation_id == investigation_id
        )
    ).scalars().first()
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Report not available for investigation {investigation_id} (status={investigation.status}).",
        )
    return InvestigationReportOut.model_validate(report)


@router.get(
    "/{investigation_id}/evidence",
    response_model=list[InvestigationEvidenceOut],
    summary="Get investigation evidence records",
)
def get_investigation_evidence(
    investigation_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> list[InvestigationEvidenceOut]:
    investigation = db.get(Investigation, investigation_id)
    if investigation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation {investigation_id} not found.",
        )

    rows = db.execute(
        select(InvestigationEvidence)
        .where(InvestigationEvidence.investigation_id == investigation_id)
        .order_by(InvestigationEvidence.timestamp.asc())
        .limit(limit)
        .offset(offset)
    ).scalars().all()
    return [InvestigationEvidenceOut.model_validate(row) for row in rows]
