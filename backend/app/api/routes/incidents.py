import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AnomalyEvidence, DetectedIncident
from app.db.session import get_db

router = APIRouter(prefix="/incidents", tags=["incidents"])


class IncidentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    detection_run_id: uuid.UUID
    simulation_run_id: uuid.UUID
    service_name: str
    severity: str
    status: str
    start_time: datetime
    end_time: datetime
    peak_z_score: float
    correlated_metrics_count: int
    title: str
    trigger_reason: str
    created_at: datetime


class EvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: uuid.UUID
    simulation_run_id: uuid.UUID
    timestamp: datetime
    service_name: str
    metric_name: str
    metric_category: str
    baseline_median: float
    baseline_mad: float
    observed_value: float
    z_score: float
    pct_change: float
    explanation: str


@router.get(
    "",
    response_model=list[IncidentOut],
    summary="List detected incidents",
)
def list_incidents(
    simulation_run_id: uuid.UUID | None = Query(default=None),
    severity: str | None = Query(default=None),
    service_name: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[IncidentOut]:
    stmt = select(DetectedIncident).order_by(DetectedIncident.start_time.desc())
    if simulation_run_id is not None:
        stmt = stmt.where(DetectedIncident.simulation_run_id == simulation_run_id)
    if severity is not None:
        stmt = stmt.where(DetectedIncident.severity == severity)
    if service_name is not None:
        stmt = stmt.where(DetectedIncident.service_name == service_name)
    stmt = stmt.limit(limit).offset(offset)

    rows = db.execute(stmt).scalars().all()
    return [IncidentOut.model_validate(row) for row in rows]


@router.get(
    "/{incident_id}",
    response_model=IncidentOut,
    summary="Retrieve details for a detected incident",
)
def get_incident(
    incident_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> IncidentOut:
    incident = db.get(DetectedIncident, incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found",
        )
    return IncidentOut.model_validate(incident)


@router.get(
    "/{incident_id}/evidence",
    response_model=list[EvidenceOut],
    summary="Retrieve anomaly evidence supporting a detected incident",
)
def get_incident_evidence(
    incident_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> list[EvidenceOut]:
    incident = db.get(DetectedIncident, incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found",
        )

    rows = db.execute(
        select(AnomalyEvidence)
        .where(AnomalyEvidence.incident_id == incident_id)
        .order_by(AnomalyEvidence.timestamp.asc())
    ).scalars().all()
    return [EvidenceOut.model_validate(row) for row in rows]
