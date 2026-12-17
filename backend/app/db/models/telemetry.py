import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SimulationRun(Base):
    """Metadata for a generated 14-day synthetic infrastructure dataset."""

    __tablename__ = "simulation_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    is_control: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    data_source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="synthetic"
    )
    source_dataset_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    pricing_assumptions: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    infrastructure_metrics: Mapped[list["InfrastructureMetric"]] = relationship(
        back_populates="simulation_run", cascade="all, delete-orphan"
    )
    api_request_logs: Mapped[list["ApiRequestLog"]] = relationship(
        back_populates="simulation_run", cascade="all, delete-orphan"
    )
    database_query_activities: Mapped[list["DatabaseQueryActivity"]] = relationship(
        back_populates="simulation_run", cascade="all, delete-orphan"
    )
    cloud_cost_records: Mapped[list["CloudCostRecord"]] = relationship(
        back_populates="simulation_run", cascade="all, delete-orphan"
    )
    developer_commits: Mapped[list["DeveloperCommit"]] = relationship(
        back_populates="simulation_run", cascade="all, delete-orphan"
    )
    deployment_records: Mapped[list["DeploymentRecord"]] = relationship(
        back_populates="simulation_run", cascade="all, delete-orphan"
    )
    imported_datasets: Mapped[list["ImportedDataset"]] = relationship(
        back_populates="simulation_run", cascade="all, delete-orphan"
    )


class InfrastructureMetric(Base):
    """Time-series metrics for API services, PostgreSQL, compute, storage, and background jobs."""

    __tablename__ = "infrastructure_metrics"
    __table_args__ = (
        Index("ix_infra_metrics_run_ts", "simulation_run_id", "timestamp"),
        Index(
            "ix_infra_metrics_run_svc_ts",
            "simulation_run_id",
            "service_name",
            "timestamp",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    service_name: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(40), nullable=False)
    cpu_utilization_pct: Mapped[float] = mapped_column(Float, nullable=False)
    memory_utilization_pct: Mapped[float] = mapped_column(Float, nullable=False)
    memory_used_mb: Mapped[float] = mapped_column(Float, nullable=False)
    disk_iops: Mapped[float] = mapped_column(Float, nullable=False)
    storage_used_gb: Mapped[float] = mapped_column(Float, nullable=False)
    network_in_mb: Mapped[float] = mapped_column(Float, nullable=False)
    network_out_mb: Mapped[float] = mapped_column(Float, nullable=False)
    active_instances: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    queue_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cache_hit_rate_pct: Mapped[float | None] = mapped_column(Float, nullable=True)

    simulation_run: Mapped["SimulationRun"] = relationship(back_populates="infrastructure_metrics")


class ApiRequestLog(Base):
    """Timestamped API request telemetry and error/retry logs."""

    __tablename__ = "api_request_logs"
    __table_args__ = (
        Index("ix_api_logs_run_ts", "simulation_run_id", "timestamp"),
        Index("ix_api_logs_run_svc_ts", "simulation_run_id", "service_name", "timestamp"),
        Index("ix_api_logs_run_status", "simulation_run_id", "status_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    service_name: Mapped[str] = mapped_column(String(80), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(160), nullable=False)
    http_method: Mapped[str] = mapped_column(String(10), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    client_type: Mapped[str] = mapped_column(String(40), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)

    simulation_run: Mapped["SimulationRun"] = relationship(back_populates="api_request_logs")


class DatabaseQueryActivity(Base):
    """PostgreSQL query execution statistics per time bucket."""

    __tablename__ = "database_query_activity"
    __table_args__ = (
        Index("ix_db_query_run_ts", "simulation_run_id", "timestamp"),
        Index("ix_db_query_run_svc_ts", "simulation_run_id", "caller_service", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    database_name: Mapped[str] = mapped_column(String(80), nullable=False)
    caller_service: Mapped[str] = mapped_column(String(80), nullable=False)
    query_fingerprint: Mapped[str] = mapped_column(String(120), nullable=False)
    query_type: Mapped[str] = mapped_column(String(20), nullable=False)
    execution_count: Mapped[int] = mapped_column(Integer, nullable=False)
    total_duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    mean_duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    rows_scanned: Mapped[int] = mapped_column(Integer, nullable=False)
    active_connections: Mapped[int] = mapped_column(Integer, nullable=False)

    simulation_run: Mapped["SimulationRun"] = relationship(
        back_populates="database_query_activities"
    )


class CloudCostRecord(Base):
    """Hourly cloud cost records derived from explicit simulation pricing assumptions."""

    __tablename__ = "cloud_cost_records"
    __table_args__ = (
        Index("ix_cloud_cost_run_ts", "simulation_run_id", "timestamp"),
        Index("ix_cloud_cost_run_cat_ts", "simulation_run_id", "service_category", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    service_category: Mapped[str] = mapped_column(String(60), nullable=False)
    service_name: Mapped[str] = mapped_column(String(80), nullable=False)
    usage_unit: Mapped[str] = mapped_column(String(40), nullable=False)
    usage_quantity: Mapped[float] = mapped_column(Float, nullable=False)
    unit_price_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)

    simulation_run: Mapped["SimulationRun"] = relationship(back_populates="cloud_cost_records")


class DeveloperCommit(Base):
    """Developer commit metadata across services (both routine and deployment-linked)."""

    __tablename__ = "developer_commits"
    __table_args__ = (
        Index("ix_dev_commits_run_ts", "simulation_run_id", "committed_at"),
        Index("ix_dev_commits_run_svc", "simulation_run_id", "service_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    service_name: Mapped[str] = mapped_column(String(80), nullable=False)
    author: Mapped[str] = mapped_column(String(80), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    files_changed: Mapped[int] = mapped_column(Integer, nullable=False)
    lines_added: Mapped[int] = mapped_column(Integer, nullable=False)
    lines_deleted: Mapped[int] = mapped_column(Integer, nullable=False)
    committed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    simulation_run: Mapped["SimulationRun"] = relationship(back_populates="developer_commits")


class DeploymentRecord(Base):
    """Deployment history linked to developer commits."""

    __tablename__ = "deployment_records"
    __table_args__ = (
        Index("ix_deployments_run_ts", "simulation_run_id", "deployed_at"),
        Index("ix_deployments_run_svc", "simulation_run_id", "service_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    deployment_id: Mapped[str] = mapped_column(String(64), nullable=False)
    service_name: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    deployed_by: Mapped[str] = mapped_column(String(80), nullable=False)
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="production")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="succeeded")
    deployed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    simulation_run: Mapped["SimulationRun"] = relationship(back_populates="deployment_records")


class ImportedDataset(Base):
    """Metadata, processing status, and provenance for imported real public traces."""

    __tablename__ = "imported_datasets"
    __table_args__ = (
        Index("ix_imported_datasets_status", "status"),
        Index("ix_imported_datasets_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    simulation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("simulation_runs.id", ondelete="CASCADE"),
        nullable=True,
    )
    dataset_format: Mapped[str] = mapped_column(String(64), nullable=False)
    source_provider: Mapped[str] = mapped_column(String(80), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="processing")
    rows_read: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_imported: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sample_every_n: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=100000)
    bucket_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    service_filter: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    provenance_notes: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    simulation_run: Mapped["SimulationRun | None"] = relationship(back_populates="imported_datasets")
