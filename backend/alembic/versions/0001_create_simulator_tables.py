"""create simulator tables

Revision ID: 0001_create_simulator_tables
Revises:
Create Date: 2026-12-09 15:05:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001_create_simulator_tables"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "simulation_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("is_control", sa.Boolean(), nullable=False),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("interval_minutes", sa.Integer(), nullable=False),
        sa.Column("pricing_assumptions", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "infrastructure_metrics",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service_name", sa.String(length=80), nullable=False),
        sa.Column("resource_type", sa.String(length=40), nullable=False),
        sa.Column("cpu_utilization_pct", sa.Float(), nullable=False),
        sa.Column("memory_utilization_pct", sa.Float(), nullable=False),
        sa.Column("memory_used_mb", sa.Float(), nullable=False),
        sa.Column("disk_iops", sa.Float(), nullable=False),
        sa.Column("storage_used_gb", sa.Float(), nullable=False),
        sa.Column("network_in_mb", sa.Float(), nullable=False),
        sa.Column("network_out_mb", sa.Float(), nullable=False),
        sa.Column("active_instances", sa.Integer(), nullable=False),
        sa.Column("queue_depth", sa.Integer(), nullable=False),
        sa.Column("cache_hit_rate_pct", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_infra_metrics_run_ts",
        "infrastructure_metrics",
        ["simulation_run_id", "timestamp"],
    )
    op.create_index(
        "ix_infra_metrics_run_svc_ts",
        "infrastructure_metrics",
        ["simulation_run_id", "service_name", "timestamp"],
    )

    op.create_table(
        "api_request_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service_name", sa.String(length=80), nullable=False),
        sa.Column("endpoint", sa.String(length=160), nullable=False),
        sa.Column("http_method", sa.String(length=10), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("client_type", sa.String(length=40), nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_api_logs_run_ts",
        "api_request_logs",
        ["simulation_run_id", "timestamp"],
    )
    op.create_index(
        "ix_api_logs_run_svc_ts",
        "api_request_logs",
        ["simulation_run_id", "service_name", "timestamp"],
    )
    op.create_index(
        "ix_api_logs_run_status",
        "api_request_logs",
        ["simulation_run_id", "status_code"],
    )

    op.create_table(
        "database_query_activity",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("database_name", sa.String(length=80), nullable=False),
        sa.Column("caller_service", sa.String(length=80), nullable=False),
        sa.Column("query_fingerprint", sa.String(length=120), nullable=False),
        sa.Column("query_type", sa.String(length=20), nullable=False),
        sa.Column("execution_count", sa.Integer(), nullable=False),
        sa.Column("total_duration_ms", sa.Float(), nullable=False),
        sa.Column("mean_duration_ms", sa.Float(), nullable=False),
        sa.Column("rows_scanned", sa.Integer(), nullable=False),
        sa.Column("active_connections", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_db_query_run_ts",
        "database_query_activity",
        ["simulation_run_id", "timestamp"],
    )
    op.create_index(
        "ix_db_query_run_svc_ts",
        "database_query_activity",
        ["simulation_run_id", "caller_service", "timestamp"],
    )

    op.create_table(
        "cloud_cost_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service_category", sa.String(length=60), nullable=False),
        sa.Column("service_name", sa.String(length=80), nullable=False),
        sa.Column("usage_unit", sa.String(length=40), nullable=False),
        sa.Column("usage_quantity", sa.Float(), nullable=False),
        sa.Column("unit_price_usd", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_cloud_cost_run_ts",
        "cloud_cost_records",
        ["simulation_run_id", "timestamp"],
    )
    op.create_index(
        "ix_cloud_cost_run_cat_ts",
        "cloud_cost_records",
        ["simulation_run_id", "service_category", "timestamp"],
    )

    op.create_table(
        "developer_commits",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("commit_sha", sa.String(length=40), nullable=False),
        sa.Column("service_name", sa.String(length=80), nullable=False),
        sa.Column("author", sa.String(length=80), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("files_changed", sa.Integer(), nullable=False),
        sa.Column("lines_added", sa.Integer(), nullable=False),
        sa.Column("lines_deleted", sa.Integer(), nullable=False),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_dev_commits_run_ts",
        "developer_commits",
        ["simulation_run_id", "committed_at"],
    )
    op.create_index(
        "ix_dev_commits_run_svc",
        "developer_commits",
        ["simulation_run_id", "service_name"],
    )

    op.create_table(
        "deployment_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("deployment_id", sa.String(length=64), nullable=False),
        sa.Column("service_name", sa.String(length=80), nullable=False),
        sa.Column("version", sa.String(length=40), nullable=False),
        sa.Column("commit_sha", sa.String(length=40), nullable=False),
        sa.Column("deployed_by", sa.String(length=80), nullable=False),
        sa.Column("environment", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("deployed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_deployments_run_ts",
        "deployment_records",
        ["simulation_run_id", "deployed_at"],
    )
    op.create_index(
        "ix_deployments_run_svc",
        "deployment_records",
        ["simulation_run_id", "service_name"],
    )

    op.create_table(
        "ground_truth_incidents",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("scenario_type", sa.String(length=64), nullable=False),
        sa.Column("affected_service", sa.String(length=80), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trigger_commit_sha", sa.String(length=40), nullable=True),
        sa.Column("root_cause_summary", sa.Text(), nullable=False),
        sa.Column("config_snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_gt_incidents_run_ts",
        "ground_truth_incidents",
        ["simulation_run_id", "start_time"],
    )


def downgrade() -> None:
    op.drop_index("ix_gt_incidents_run_ts", table_name="ground_truth_incidents")
    op.drop_table("ground_truth_incidents")

    op.drop_index("ix_deployments_run_svc", table_name="deployment_records")
    op.drop_index("ix_deployments_run_ts", table_name="deployment_records")
    op.drop_table("deployment_records")

    op.drop_index("ix_dev_commits_run_svc", table_name="developer_commits")
    op.drop_index("ix_dev_commits_run_ts", table_name="developer_commits")
    op.drop_table("developer_commits")

    op.drop_index("ix_cloud_cost_run_cat_ts", table_name="cloud_cost_records")
    op.drop_index("ix_cloud_cost_run_ts", table_name="cloud_cost_records")
    op.drop_table("cloud_cost_records")

    op.drop_index("ix_db_query_run_svc_ts", table_name="database_query_activity")
    op.drop_index("ix_db_query_run_ts", table_name="database_query_activity")
    op.drop_table("database_query_activity")

    op.drop_index("ix_api_logs_run_status", table_name="api_request_logs")
    op.drop_index("ix_api_logs_run_svc_ts", table_name="api_request_logs")
    op.drop_index("ix_api_logs_run_ts", table_name="api_request_logs")
    op.drop_table("api_request_logs")

    op.drop_index("ix_infra_metrics_run_svc_ts", table_name="infrastructure_metrics")
    op.drop_index("ix_infra_metrics_run_ts", table_name="infrastructure_metrics")
    op.drop_table("infrastructure_metrics")

    op.drop_table("simulation_runs")
