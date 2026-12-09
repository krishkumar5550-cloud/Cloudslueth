"""create detection tables

Revision ID: 0002_create_detection_tables
Revises: 0001_create_simulator_tables
Create Date: 2026-12-09 16:08:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_create_detection_tables"
down_revision: Union[str, Sequence[str], None] = "0001_create_simulator_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "detection_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("config_snapshot", sa.JSON(), nullable=False),
        sa.Column("incidents_detected", sa.Integer(), nullable=False),
        sa.Column("evidence_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_detection_runs_sim_created",
        "detection_runs",
        ["simulation_run_id", "created_at"],
    )

    op.create_table(
        "detected_incidents",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("detection_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("service_name", sa.String(length=80), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("peak_z_score", sa.Float(), nullable=False),
        sa.Column("correlated_metrics_count", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("trigger_reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["detection_run_id"], ["detection_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_detected_incidents_sim_start",
        "detected_incidents",
        ["simulation_run_id", "start_time"],
    )
    op.create_index(
        "ix_detected_incidents_run_sev",
        "detected_incidents",
        ["detection_run_id", "severity"],
    )
    op.create_index(
        "ix_detected_incidents_svc",
        "detected_incidents",
        ["simulation_run_id", "service_name"],
    )

    op.create_table(
        "anomaly_evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("incident_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service_name", sa.String(length=80), nullable=False),
        sa.Column("metric_name", sa.String(length=80), nullable=False),
        sa.Column("metric_category", sa.String(length=40), nullable=False),
        sa.Column("baseline_median", sa.Float(), nullable=False),
        sa.Column("baseline_mad", sa.Float(), nullable=False),
        sa.Column("observed_value", sa.Float(), nullable=False),
        sa.Column("z_score", sa.Float(), nullable=False),
        sa.Column("pct_change", sa.Float(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["incident_id"], ["detected_incidents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_anomaly_evidence_inc_ts",
        "anomaly_evidence",
        ["incident_id", "timestamp"],
    )
    op.create_index(
        "ix_anomaly_evidence_sim_ts",
        "anomaly_evidence",
        ["simulation_run_id", "timestamp"],
    )


def downgrade() -> None:
    op.drop_index("ix_anomaly_evidence_sim_ts", table_name="anomaly_evidence")
    op.drop_index("ix_anomaly_evidence_inc_ts", table_name="anomaly_evidence")
    op.drop_table("anomaly_evidence")

    op.drop_index("ix_detected_incidents_svc", table_name="detected_incidents")
    op.drop_index("ix_detected_incidents_run_sev", table_name="detected_incidents")
    op.drop_index("ix_detected_incidents_sim_start", table_name="detected_incidents")
    op.drop_table("detected_incidents")

    op.drop_index("ix_detection_runs_sim_created", table_name="detection_runs")
    op.drop_table("detection_runs")
