from __future__ import annotations

import json
import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedPrincipal, require_permission
from app.core.permissions import DASHBOARD_READ, DETECTION_RUN
from app.datasets.importer import (
    DatasetImportConfig,
    DatasetValidationError,
    import_dataset_file,
    preview_dataset_file,
)
from app.db.models import ImportedDataset, SimulationRun
from app.db.session import get_db

router = APIRouter(prefix="/datasets", tags=["datasets"])

MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB streaming cap
CHUNK_BYTES = 1024 * 1024


class ImportedDatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    simulation_run_id: uuid.UUID | None
    dataset_format: str
    source_provider: str
    original_filename: str
    status: str
    rows_read: int
    rows_imported: int
    rows_skipped: int
    sample_every_n: int
    max_rows: int
    bucket_minutes: int
    service_filter: str | None
    error_message: str | None
    provenance_notes: dict[str, Any]
    created_by: str | None
    owner_user_id: uuid.UUID | None = None
    created_at: datetime
    completed_at: datetime | None


class DatasetPreviewOut(BaseModel):
    columns: list[str]
    sample_rows: list[dict[str, Any]]
    detected_format: str
    suggested_mapping: dict[str, str]


class DemoSeedOut(BaseModel):
    simulation_run_id: uuid.UUID
    name: str
    message: str


async def _spool_upload_to_temp(file: UploadFile, filename: str) -> Path:
    suffix = "".join(Path(filename).suffixes[-2:]) or Path(filename).suffix
    fd, raw_path = tempfile.mkstemp(prefix="cs_trace_", suffix=suffix)
    os.close(fd)
    tmp_path = Path(raw_path)

    total_bytes = 0
    try:
        with open(tmp_path, "wb") as out:
            while True:
                chunk = await file.read(CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail="Uploaded dataset exceeds the 100 MB limit.",
                    )
                out.write(chunk)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    if total_bytes == 0:
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Uploaded dataset file is empty.",
        )
    return tmp_path


@router.get(
    "",
    response_model=list[ImportedDatasetOut],
    summary="List imported datasets visible to the current user",
)
def list_imported_datasets(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> list[ImportedDatasetOut]:
    stmt = select(ImportedDataset).order_by(ImportedDataset.created_at.desc())
    if "admin" not in principal.roles and principal.user_id is not None:
        stmt = stmt.where(
            or_(
                ImportedDataset.owner_user_id == principal.user_id,
                ImportedDataset.owner_user_id.is_(None),
            )
        )
    rows = db.execute(stmt.limit(limit)).scalars().all()
    return [ImportedDatasetOut.model_validate(r) for r in rows]


@router.post(
    "/preview",
    response_model=DatasetPreviewOut,
    summary="Preview headers, sample rows, and suggested column mapping before importing",
)
async def preview_real_dataset(
    file: UploadFile = File(...),
    _: AuthenticatedPrincipal = Depends(require_permission(DETECTION_RUN)),
) -> DatasetPreviewOut:
    filename = file.filename or "uploaded_trace.csv"
    tmp_path: Path | None = None
    try:
        tmp_path = await _spool_upload_to_temp(file, filename)
        preview = preview_dataset_file(tmp_path, filename)
        return DatasetPreviewOut(
            columns=preview.columns,
            sample_rows=preview.sample_rows,
            detected_format=preview.detected_format,
            suggested_mapping=preview.suggested_mapping,
        )
    except DatasetValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    finally:
        await file.close()
        if tmp_path and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


@router.post(
    "/import",
    response_model=ImportedDatasetOut,
    status_code=status.HTTP_201_CREATED,
    summary="Stream and import a local real public or custom trace (.csv, .csv.gz, .jsonl, .jsonl.gz)",
)
async def import_real_dataset(
    file: UploadFile = File(...),
    name: str = Form(..., min_length=1, max_length=120),
    dataset_format: str = Form(default="auto"),
    sample_every_n: int = Form(default=1, ge=1, le=1000),
    max_rows: int = Form(default=100_000, ge=1, le=1_000_000),
    bucket_minutes: int = Form(default=5, ge=1, le=60),
    service_filter: str | None = Form(default=None),
    column_mapping: str | None = Form(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(DETECTION_RUN)),
) -> ImportedDatasetOut:
    filename = file.filename or "uploaded_trace.csv"
    parsed_mapping: dict[str, str] | None = None
    if column_mapping and column_mapping.strip():
        try:
            raw_map = json.loads(column_mapping)
            if not isinstance(raw_map, dict):
                raise ValueError
            parsed_mapping = {str(k): str(v) for k, v in raw_map.items() if v}
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="column_mapping must be a valid JSON object.",
            ) from exc

    tmp_path: Path | None = None
    try:
        tmp_path = await _spool_upload_to_temp(file, filename)
        cfg = DatasetImportConfig(
            name=name.strip(),
            dataset_format=dataset_format.strip(),
            sample_every_n=sample_every_n,
            max_rows=max_rows,
            bucket_minutes=bucket_minutes,
            service_filter=service_filter.strip() if service_filter else None,
            column_mapping=parsed_mapping,
            created_by=principal.email,
            owner_user_id=principal.user_id,
        )
        result = import_dataset_file(db, tmp_path, filename, cfg)
        rec = db.get(ImportedDataset, result.imported_dataset_id)
        return ImportedDatasetOut.model_validate(rec)
    except DatasetValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    finally:
        await file.close()
        if tmp_path and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


@router.delete(
    "/{dataset_id}",
    status_code=status.HTTP_200_OK,
    summary="Delete an imported dataset and its telemetry (owner or admin only)",
)
def delete_imported_dataset(
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(DETECTION_RUN)),
) -> dict[str, str]:
    rec = db.get(ImportedDataset, dataset_id)
    if rec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"ImportedDataset {dataset_id} not found.",
        )

    is_admin = "admin" in principal.roles
    if not is_admin and principal.user_id is not None and rec.owner_user_id != principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to delete this dataset.",
        )

    sim_run_id = rec.simulation_run_id
    db.delete(rec)
    if sim_run_id is not None:
        sim_run = db.get(SimulationRun, sim_run_id)
        if sim_run is not None:
            db.delete(sim_run)
    db.commit()
    return {"status": "deleted", "dataset_id": str(dataset_id)}


@router.delete(
    "/runs/{run_id}",
    status_code=status.HTTP_200_OK,
    summary="Delete a simulation/dataset run and all linked telemetry (owner or admin only)",
)
def delete_simulation_run(
    run_id: uuid.UUID,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(DETECTION_RUN)),
) -> dict[str, str]:
    sim_run = db.get(SimulationRun, run_id)
    if sim_run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"SimulationRun {run_id} not found.",
        )

    is_admin = "admin" in principal.roles
    if not is_admin and principal.user_id is not None and sim_run.owner_user_id != principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to delete this dataset.",
        )

    db.delete(sim_run)
    db.commit()
    return {"status": "deleted", "simulation_run_id": str(run_id)}


def _ensure_demo_metadata_row(
    db: Session,
    run_id: uuid.UUID,
    run_name: str,
    rows_count: int,
    actor: str,
) -> None:
    existing_meta = db.execute(
        select(ImportedDataset).where(ImportedDataset.simulation_run_id == run_id)
    ).scalars().first()
    if existing_meta is not None:
        return
    now = datetime.now(timezone.utc)
    db.add(
        ImportedDataset(
            id=uuid.uuid4(),
            simulation_run_id=run_id,
            dataset_format="synthetic_simulator",
            source_provider="CloudSleuth Synthetic Simulator",
            original_filename=f"{run_name} (synthetic)",
            status="completed",
            rows_read=rows_count,
            rows_imported=rows_count,
            rows_skipped=0,
            sample_every_n=1,
            max_rows=rows_count or 1,
            bucket_minutes=15,
            created_by=actor,
            owner_user_id=None,
            provenance_notes={
                "data_source_type": "synthetic",
                "scenarios": ["missing_cache_config"],
                "available_metrics": [
                    "cpu_utilization_pct",
                    "memory_utilization_pct",
                    "cache_hit_rate_pct",
                    "api_latency_ms",
                    "api_error_rate",
                    "db_query_executions",
                    "hourly_cost_usd",
                ],
                "disclaimer": "Synthetic 2-day infrastructure dataset for demonstration and testing.",
            },
            completed_at=now,
        )
    )
    db.commit()


@router.post(
    "/seed-demo",
    response_model=DemoSeedOut,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a synthetic demo dataset with injected incidents for testing",
)
def seed_synthetic_demo_dataset(
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(DETECTION_RUN)),
) -> DemoSeedOut:
    existing = db.execute(
        select(SimulationRun).where(SimulationRun.name == "cloudsleuth-demo-2d")
    ).scalars().first()
    if existing is not None:
        _ensure_demo_metadata_row(db, existing.id, existing.name, 0, principal.email)
        return DemoSeedOut(
            simulation_run_id=existing.id,
            name=existing.name,
            message="Synthetic demo dataset is already loaded.",
        )

    # Import simulator generator dynamically without shadowing backend `app`
    sim_app_dir = str(Path(__file__).resolve().parents[4] / "simulator" / "app")
    import app as _backend_app

    if sim_app_dir not in _backend_app.__path__:
        _backend_app.__path__.append(sim_app_dir)

    from app.config import IncidentConfig, ScenarioType, SimulationConfig
    from app.generator import generate_dataset, persist_dataset

    cfg = SimulationConfig(
        name="cloudsleuth-demo-2d",
        seed=202612,
        days=2,
        start_time=datetime(2026, 11, 1, tzinfo=timezone.utc),
        is_control=False,
        incidents=(
            IncidentConfig(
                scenario_type=ScenarioType.MISSING_CACHE_CONFIG,
                start_offset_hours=28.0,
                duration_hours=8.0,
                affected_service="catalog-api",
                severity="critical",
            ),
        ),
    )
    dataset = generate_dataset(cfg)
    total_rows = (
        len(dataset.infrastructure_metrics)
        + len(dataset.api_request_logs)
        + len(dataset.database_query_activity)
        + len(dataset.cloud_cost_records)
    )
    existing_by_id = db.get(SimulationRun, dataset.run_id)
    if existing_by_id is not None:
        _ensure_demo_metadata_row(
            db, existing_by_id.id, existing_by_id.name, total_rows, principal.email
        )
        return DemoSeedOut(
            simulation_run_id=existing_by_id.id,
            name=existing_by_id.name,
            message="Synthetic demo dataset is already loaded.",
        )
    run_id = persist_dataset(db, dataset)
    _ensure_demo_metadata_row(db, run_id, cfg.name, total_rows, principal.email)
    return DemoSeedOut(
        simulation_run_id=run_id,
        name=cfg.name,
        message="Generated 2-day synthetic demo dataset with missing_cache_config incident.",
    )
