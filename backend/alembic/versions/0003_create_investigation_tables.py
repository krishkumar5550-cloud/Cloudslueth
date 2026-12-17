"""create investigation tables

Revision ID: 0003_create_investigation_tables
Revises: 0002_create_detection_tables
Create Date: 2026-12-09 20:05:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_create_investigation_tables"
down_revision: Union[str, Sequence[str], None] = "0002_create_detection_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "investigations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("incident_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["incident_id"], ["detected_incidents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_investigations_incident_status",
        "investigations",
        ["incident_id", "status"],
    )
    op.create_index(
        "ix_investigations_sim_created",
        "investigations",
        ["simulation_run_id", "created_at"],
    )

    op.create_table(
        "investigation_tool_executions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("investigation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("arguments_json", sa.JSON(), nullable=False),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["investigation_id"], ["investigations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_inv_tool_exec_inv_created",
        "investigation_tool_executions",
        ["investigation_id", "created_at"],
    )

    op.create_table(
        "investigation_evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("investigation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_table", sa.String(length=64), nullable=False),
        sa.Column("source_record_id", sa.String(length=64), nullable=False),
        sa.Column("source_ref", sa.String(length=128), nullable=False),
        sa.Column("evidence_type", sa.String(length=40), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("raw_excerpt", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["investigation_id"], ["investigations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_inv_evidence_inv_ts",
        "investigation_evidence",
        ["investigation_id", "timestamp"],
    )
    op.create_index(
        "ix_inv_evidence_source_ref",
        "investigation_evidence",
        ["investigation_id", "source_ref"],
    )

    op.create_table(
        "investigation_hypotheses",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("investigation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("is_supported", sa.Boolean(), nullable=False),
        sa.Column("supporting_source_refs", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["investigation_id"], ["investigations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_inv_hypotheses_inv_kind",
        "investigation_hypotheses",
        ["investigation_id", "kind"],
    )

    op.create_table(
        "investigation_reports",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("investigation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("incident_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("affected_service", sa.String(length=80), nullable=False),
        sa.Column("incident_start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("detection_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("likely_root_cause", sa.Text(), nullable=False),
        sa.Column("confidence_level", sa.String(length=24), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("confidence_explanation", sa.Text(), nullable=False),
        sa.Column("estimated_additional_cost_usd", sa.Float(), nullable=False),
        sa.Column("recommended_next_step", sa.Text(), nullable=False),
        sa.Column("investigation_status", sa.String(length=32), nullable=False),
        sa.Column("evidence_source_ids", sa.JSON(), nullable=False),
        sa.Column("structured_report", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["incident_id"], ["detected_incidents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["investigation_id"], ["investigations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("investigation_id"),
    )
    op.create_index(
        "ix_inv_reports_incident",
        "investigation_reports",
        ["incident_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_inv_reports_incident", table_name="investigation_reports")
    op.drop_table("investigation_reports")

    op.drop_index("ix_inv_hypotheses_inv_kind", table_name="investigation_hypotheses")
    op.drop_table("investigation_hypotheses")

    op.drop_index("ix_inv_evidence_source_ref", table_name="investigation_evidence")
    op.drop_index("ix_inv_evidence_inv_ts", table_name="investigation_evidence")
    op.drop_table("investigation_evidence")

    op.drop_index("ix_inv_tool_exec_inv_created", table_name="investigation_tool_executions")
    op.drop_table("investigation_tool_executions")

    op.drop_index("ix_investigations_sim_created", table_name="investigations")
    op.drop_index("ix_investigations_incident_status", table_name="investigations")
    op.drop_table("investigations")
