import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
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


class Investigation(Base):
    """Tracks an AI-powered incident investigation lifecycle."""

    __tablename__ = "investigations"
    __table_args__ = (
        Index("ix_investigations_incident_status", "incident_id", "status"),
        Index("ix_investigations_sim_created", "simulation_run_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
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
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tool_executions: Mapped[list["InvestigationToolExecution"]] = relationship(
        back_populates="investigation", cascade="all, delete-orphan"
    )
    evidence_items: Mapped[list["InvestigationEvidence"]] = relationship(
        back_populates="investigation", cascade="all, delete-orphan"
    )
    hypotheses: Mapped[list["InvestigationHypothesis"]] = relationship(
        back_populates="investigation", cascade="all, delete-orphan"
    )
    report: Mapped["InvestigationReport | None"] = relationship(
        back_populates="investigation", cascade="all, delete-orphan", uselist=False
    )


class InvestigationToolExecution(Base):
    """Audit log of every read-only tool call executed during an investigation."""

    __tablename__ = "investigation_tool_executions"
    __table_args__ = (
        Index("ix_inv_tool_exec_inv_created", "investigation_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigations.id", ondelete="CASCADE"),
        nullable=False,
    )
    tool_name: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    arguments_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    investigation: Mapped["Investigation"] = relationship(back_populates="tool_executions")


class InvestigationEvidence(Base):
    """Real database evidence retrieved by tools and linked to an investigation."""

    __tablename__ = "investigation_evidence"
    __table_args__ = (
        Index("ix_inv_evidence_inv_ts", "investigation_id", "timestamp"),
        Index("ix_inv_evidence_source_ref", "investigation_id", "source_ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigations.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_table: Mapped[str] = mapped_column(String(64), nullable=False)
    source_record_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(40), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    raw_excerpt: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    investigation: Mapped["Investigation"] = relationship(back_populates="evidence_items")


class InvestigationHypothesis(Base):
    """Primary and alternative hypotheses evaluated during an investigation."""

    __tablename__ = "investigation_hypotheses"
    __table_args__ = (
        Index("ix_inv_hypotheses_inv_kind", "investigation_id", "kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigations.id", ondelete="CASCADE"),
        nullable=False,
    )
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)  # primary | alternative
    is_supported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    supporting_source_refs: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    investigation: Mapped["Investigation"] = relationship(back_populates="hypotheses")


class InvestigationReport(Base):
    """Structured final investigation report persisted in PostgreSQL."""

    __tablename__ = "investigation_reports"
    __table_args__ = (
        Index("ix_inv_reports_incident", "incident_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    investigation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("detected_incidents.id", ondelete="CASCADE"),
        nullable=False,
    )
    affected_service: Mapped[str] = mapped_column(String(80), nullable=False)
    incident_start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    detection_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    likely_root_cause: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_level: Mapped[str] = mapped_column(String(24), nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_additional_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    recommended_next_step: Mapped[str] = mapped_column(Text, nullable=False)
    investigation_status: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence_source_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    structured_report: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    investigation: Mapped["Investigation"] = relationship(back_populates="report")
