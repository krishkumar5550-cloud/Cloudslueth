import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedPrincipal, require_permission
from app.core.permissions import DETECTION_RUN
from app.db.models import DetectedIncident
from app.db.session import get_db
from app.detection.config import DetectionConfig
from app.detection.engine import AnomalyDetectionEngine
from app.investigation.orchestrator import InvestigationOrchestrator

router = APIRouter(prefix="/detection", tags=["detection"])


class RunDetectionRequest(BaseModel):
    simulation_run_id: uuid.UUID
    replace_existing: bool = True
    auto_investigate: bool = False


class RunDetectionResponse(BaseModel):
    detection_run_id: uuid.UUID
    simulation_run_id: uuid.UUID
    incidents_detected: int
    evidence_count: int
    investigations_triggered: int = 0


@router.post(
    "/run",
    response_model=RunDetectionResponse,
    status_code=status.HTTP_200_OK,
    summary="Run statistical anomaly detection on a simulation run",
)
def run_detection(
    payload: RunDetectionRequest,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DETECTION_RUN)),
) -> RunDetectionResponse:
    config = DetectionConfig(replace_existing=payload.replace_existing)
    engine = AnomalyDetectionEngine(config=config)
    try:
        summary = engine.run(db, payload.simulation_run_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    investigations_triggered = 0
    if payload.auto_investigate and summary.incidents_detected > 0:
        incidents = db.execute(
            select(DetectedIncident).where(
                DetectedIncident.detection_run_id == summary.detection_run_id
            )
        ).scalars().all()
        orchestrator = InvestigationOrchestrator()
        for inc in incidents:
            orchestrator.investigate_incident(db, inc.id)
            investigations_triggered += 1

    return RunDetectionResponse(
        detection_run_id=summary.detection_run_id,
        simulation_run_id=summary.simulation_run_id,
        incidents_detected=summary.incidents_detected,
        evidence_count=summary.evidence_count,
        investigations_triggered=investigations_triggered,
    )
