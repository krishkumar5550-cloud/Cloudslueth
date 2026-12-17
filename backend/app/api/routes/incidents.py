import uuid
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes.investigations import InvestigationOut
from app.core.auth import AuthenticatedPrincipal, require_permission
from app.core.permissions import DASHBOARD_READ
from app.db.models import (
    AnomalyEvidence,
    ApiRequestLog,
    DatabaseQueryActivity,
    DeploymentRecord,
    DetectedIncident,
    DeveloperCommit,
    InfrastructureMetric,
    Investigation,
)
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
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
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
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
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
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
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


@router.get(
    "/{incident_id}/investigations",
    response_model=list[InvestigationOut],
    summary="Retrieve investigation history for a detected incident",
)
def get_incident_investigations(
    incident_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> list[InvestigationOut]:
    incident = db.get(DetectedIncident, incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found",
        )

    rows = db.execute(
        select(Investigation)
        .where(Investigation.incident_id == incident_id)
        .order_by(Investigation.created_at.desc())
    ).scalars().all()
    return [InvestigationOut.model_validate(row) for row in rows]


class IncidentContextResponse(BaseModel):
    incident_id: uuid.UUID
    related_metrics: list[dict[str, Any]]
    related_logs: list[dict[str, Any]]
    related_db_queries: list[dict[str, Any]]
    related_deployments: list[dict[str, Any]]


@router.get(
    "/{incident_id}/context",
    response_model=IncidentContextResponse,
    summary="Retrieve metrics, logs, DB queries, and deployments around an incident",
)
def get_incident_context(
    incident_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> IncidentContextResponse:
    incident = db.get(DetectedIncident, incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found",
        )

    w_start = incident.start_time - timedelta(hours=2)
    w_end = incident.end_time + timedelta(hours=1)

    metrics = db.execute(
        select(InfrastructureMetric)
        .where(
            InfrastructureMetric.simulation_run_id == incident.simulation_run_id,
            InfrastructureMetric.service_name == incident.service_name,
            InfrastructureMetric.timestamp >= w_start,
            InfrastructureMetric.timestamp <= w_end,
        )
        .order_by(InfrastructureMetric.timestamp.asc())
        .limit(100)
    ).scalars().all()

    logs = db.execute(
        select(ApiRequestLog)
        .where(
            ApiRequestLog.simulation_run_id == incident.simulation_run_id,
            ApiRequestLog.service_name == incident.service_name,
            ApiRequestLog.timestamp >= w_start,
            ApiRequestLog.timestamp <= w_end,
        )
        .order_by(ApiRequestLog.status_code.desc(), ApiRequestLog.timestamp.desc())
        .limit(40)
    ).scalars().all()

    db_queries = db.execute(
        select(DatabaseQueryActivity)
        .where(
            DatabaseQueryActivity.simulation_run_id == incident.simulation_run_id,
            DatabaseQueryActivity.caller_service == incident.service_name,
            DatabaseQueryActivity.timestamp >= w_start,
            DatabaseQueryActivity.timestamp <= w_end,
        )
        .order_by(DatabaseQueryActivity.total_duration_ms.desc())
        .limit(30)
    ).scalars().all()

    deployments = db.execute(
        select(DeploymentRecord)
        .where(
            DeploymentRecord.simulation_run_id == incident.simulation_run_id,
            DeploymentRecord.service_name == incident.service_name,
            DeploymentRecord.deployed_at >= incident.start_time - timedelta(hours=4),
            DeploymentRecord.deployed_at <= w_end,
        )
        .order_by(DeploymentRecord.deployed_at.desc())
        .limit(20)
    ).scalars().all()

    commits_by_sha = {}
    if deployments:
        shas = [d.commit_sha for d in deployments]
        com_rows = db.execute(
            select(DeveloperCommit).where(
                DeveloperCommit.simulation_run_id == incident.simulation_run_id,
                DeveloperCommit.commit_sha.in_(shas),
            )
        ).scalars().all()
        commits_by_sha = {c.commit_sha: c for c in com_rows}

    return IncidentContextResponse(
        incident_id=incident.id,
        related_metrics=[
            {
                "id": m.id,
                "timestamp": m.timestamp.isoformat(),
                "cpu_utilization_pct": m.cpu_utilization_pct,
                "memory_utilization_pct": m.memory_utilization_pct,
                "disk_iops": m.disk_iops,
                "cache_hit_rate_pct": m.cache_hit_rate_pct,
                "queue_depth": m.queue_depth,
            }
            for m in metrics
        ],
        related_logs=[
            {
                "id": l.id,
                "timestamp": l.timestamp.isoformat(),
                "endpoint": l.endpoint,
                "http_method": l.http_method,
                "status_code": l.status_code,
                "request_count": l.request_count,
                "retry_count": l.retry_count,
                "latency_ms": l.latency_ms,
                "trace_id": l.trace_id,
            }
            for l in logs
        ],
        related_db_queries=[
            {
                "id": q.id,
                "timestamp": q.timestamp.isoformat(),
                "query_type": q.query_type,
                "query_fingerprint": q.query_fingerprint,
                "execution_count": q.execution_count,
                "mean_duration_ms": q.mean_duration_ms,
                "rows_scanned": q.rows_scanned,
            }
            for q in db_queries
        ],
        related_deployments=[
            {
                "id": d.id,
                "deployment_id": d.deployment_id,
                "version": d.version,
                "commit_sha": d.commit_sha,
                "deployed_by": d.deployed_by,
                "deployed_at": d.deployed_at.isoformat(),
                "commit_message": commits_by_sha[d.commit_sha].message
                if d.commit_sha in commits_by_sha
                else None,
            }
            for d in deployments
        ],
    )
