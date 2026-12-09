import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.detection.config import DetectionConfig
from app.detection.engine import AnomalyDetectionEngine

router = APIRouter(prefix="/detection", tags=["detection"])


class RunDetectionRequest(BaseModel):
    simulation_run_id: uuid.UUID
    replace_existing: bool = True


class RunDetectionResponse(BaseModel):
    detection_run_id: uuid.UUID
    simulation_run_id: uuid.UUID
    incidents_detected: int
    evidence_count: int


@router.post(
    "/run",
    response_model=RunDetectionResponse,
    status_code=status.HTTP_200_OK,
    summary="Run statistical anomaly detection on a simulation run",
)
def run_detection(
    payload: RunDetectionRequest,
    db: Session = Depends(get_db),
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

    return RunDetectionResponse(
        detection_run_id=summary.detection_run_id,
        simulation_run_id=summary.simulation_run_id,
        incidents_detected=summary.incidents_detected,
        evidence_count=summary.evidence_count,
    )
