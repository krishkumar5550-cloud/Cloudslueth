import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DetectionRun(Base):
    """Metadata for an anomaly detection execution over a simulation run."""

    __tablename__ = "detection_runs"
    __table_args__ = (
        Index("ix_detection_runs_sim_created", "simulation_run_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    incidents_detected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evidence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    incidents: Mapped[list["DetectedIncident"]] = relationship(
        back_populates="detection_run", cascade="all, delete-orphan"
    )


class DetectedIncident(Base):
    """Correlated infrastructure incident detected by the statistical engine."""

    __tablename__ = "detected_incidents"
    __table_args__ = (
        Index("ix_detected_incidents_sim_start", "simulation_run_id", "start_time"),
        Index("ix_detected_incidents_run_sev", "detection_run_id", "severity"),
        Index("ix_detected_incidents_svc", "simulation_run_id", "service_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    detection_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("detection_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    service_name: Mapped[str] = mapped_column(String(80), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open")
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    peak_z_score: Mapped[float] = mapped_column(Float, nullable=False)
    correlated_metrics_count: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    trigger_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    detection_run: Mapped["DetectionRun"] = relationship(back_populates="incidents")
    evidence: Mapped[list["AnomalyEvidence"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )


class AnomalyEvidence(Base):
    """Individual metric anomaly observation supporting a DetectedIncident."""

    __tablename__ = "anomaly_evidence"
    __table_args__ = (
        Index("ix_anomaly_evidence_inc_ts", "incident_id", "timestamp"),
        Index("ix_anomaly_evidence_sim_ts", "simulation_run_id", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("detected_incidents.id", ondelete="CASCADE"),
        nullable=False,
    )
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    service_name: Mapped[str] = mapped_column(String(80), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(80), nullable=False)
    metric_category: Mapped[str] = mapped_column(String(40), nullable=False)
    baseline_median: Mapped[float] = mapped_column(Float, nullable=False)
    baseline_mad: Mapped[float] = mapped_column(Float, nullable=False)
    observed_value: Mapped[float] = mapped_column(Float, nullable=False)
    z_score: Mapped[float] = mapped_column(Float, nullable=False)
    pct_change: Mapped[float] = mapped_column(Float, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)

    incident: Mapped["DetectedIncident"] = relationship(back_populates="evidence")
