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
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SimulatorServiceState(Base):
    """Mutable local simulator state modified exclusively by allowlisted remediation actions."""

    __tablename__ = "simulator_service_states"
    __table_args__ = (
        UniqueConstraint("simulation_run_id", "service_name", name="uq_sim_state_run_service"),
        Index("ix_sim_state_run_svc", "simulation_run_id", "service_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    service_name: Mapped[str] = mapped_column(String(80), nullable=False)
    cache_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    cache_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=300)
    retry_policy: Mapped[str] = mapped_column(
        String(64), nullable=False, default="exponential_backoff_jitter"
    )
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    job_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rate_limit_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rate_limit_rps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    restart_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_restarted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    def snapshot(self) -> dict[str, Any]:
        return {
            "service_name": self.service_name,
            "cache_enabled": self.cache_enabled,
            "cache_ttl_seconds": self.cache_ttl_seconds,
            "retry_policy": self.retry_policy,
            "max_retries": self.max_retries,
            "job_paused": self.job_paused,
            "rate_limit_enabled": self.rate_limit_enabled,
            "rate_limit_rps": self.rate_limit_rps,
            "restart_count": self.restart_count,
            "last_restarted_at": self.last_restarted_at.isoformat()
            if self.last_restarted_at
            else None,
        }


class RemediationProposal(Base):
    """Human-reviewable remediation proposal derived from an investigation report."""

    __tablename__ = "remediation_proposals"
    __table_args__ = (
        Index("ix_rem_proposals_sim_status", "simulation_run_id", "status"),
        Index("ix_rem_proposals_incident", "incident_id"),
        Index("ix_rem_proposals_investigation", "investigation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("detected_incidents.id", ondelete="CASCADE"),
        nullable=False,
    )
    investigation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigations.id", ondelete="CASCADE"),
        nullable=False,
    )
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    affected_service: Mapped[str] = mapped_column(String(80), nullable=False)
    problem_description: Mapped[str] = mapped_column(Text, nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    action_parameters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    supporting_evidence: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    expected_result: Mapped[str] = mapped_column(Text, nullable=False)
    potential_risks: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_level: Mapped[str] = mapped_column(String(24), nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_approval")
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    execution: Mapped["RemediationExecution | None"] = relationship(
        back_populates="proposal", cascade="all, delete-orphan", uselist=False
    )
    audit_logs: Mapped[list["RemediationAuditLog"]] = relationship(
        back_populates="proposal", cascade="all, delete-orphan"
    )


class RemediationExecution(Base):
    """Tracks execution, before/after simulator state, and post-remediation verification."""

    __tablename__ = "remediation_executions"
    __table_args__ = (
        Index("ix_rem_exec_sim_status", "simulation_run_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("remediation_proposals.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="executing")
    before_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    verification_result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    proposal: Mapped["RemediationProposal"] = relationship(back_populates="execution")


class RemediationAuditLog(Base):
    """Immutable audit log of every approval, rejection, execution, and verification event."""

    __tablename__ = "remediation_audit_logs"
    __table_args__ = (
        Index("ix_rem_audit_proposal_created", "proposal_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("remediation_proposals.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    proposal: Mapped["RemediationProposal"] = relationship(back_populates="audit_logs")
