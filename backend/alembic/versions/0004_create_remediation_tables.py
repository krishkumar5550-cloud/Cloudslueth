"""create remediation tables

Revision ID: 0004_create_remediation_tables
Revises: 0003_create_investigation_tables
Create Date: 2026-12-13 18:42:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_create_remediation_tables"
down_revision: Union[str, Sequence[str], None] = "0003_create_investigation_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "simulator_service_states",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("service_name", sa.String(length=80), nullable=False),
        sa.Column("cache_enabled", sa.Boolean(), nullable=False),
        sa.Column("cache_ttl_seconds", sa.Integer(), nullable=False),
        sa.Column("retry_policy", sa.String(length=64), nullable=False),
        sa.Column("max_retries", sa.Integer(), nullable=False),
        sa.Column("job_paused", sa.Boolean(), nullable=False),
        sa.Column("rate_limit_enabled", sa.Boolean(), nullable=False),
        sa.Column("rate_limit_rps", sa.Integer(), nullable=True),
        sa.Column("restart_count", sa.Integer(), nullable=False),
        sa.Column("last_restarted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("simulation_run_id", "service_name", name="uq_sim_state_run_service"),
    )
    op.create_index(
        "ix_sim_state_run_svc",
        "simulator_service_states",
        ["simulation_run_id", "service_name"],
    )

    op.create_table(
        "remediation_proposals",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("incident_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("investigation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("affected_service", sa.String(length=80), nullable=False),
        sa.Column("problem_description", sa.Text(), nullable=False),
        sa.Column("action_type", sa.String(length=64), nullable=False),
        sa.Column("action_parameters", sa.JSON(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("supporting_evidence", sa.JSON(), nullable=False),
        sa.Column("expected_result", sa.Text(), nullable=False),
        sa.Column("potential_risks", sa.Text(), nullable=False),
        sa.Column("confidence_level", sa.String(length=24), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("approved_by", sa.String(length=120), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_by", sa.String(length=120), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["incident_id"], ["detected_incidents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["investigation_id"], ["investigations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_rem_proposals_sim_status",
        "remediation_proposals",
        ["simulation_run_id", "status"],
    )
    op.create_index("ix_rem_proposals_incident", "remediation_proposals", ["incident_id"])
    op.create_index(
        "ix_rem_proposals_investigation", "remediation_proposals", ["investigation_id"]
    )

    op.create_table(
        "remediation_executions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("proposal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("action_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("before_state", sa.JSON(), nullable=False),
        sa.Column("after_state", sa.JSON(), nullable=True),
        sa.Column("verification_result", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["proposal_id"], ["remediation_proposals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("proposal_id"),
    )
    op.create_index(
        "ix_rem_exec_sim_status",
        "remediation_executions",
        ["simulation_run_id", "status"],
    )

    op.create_table(
        "remediation_audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("proposal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("actor", sa.String(length=120), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["proposal_id"], ["remediation_proposals.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_rem_audit_proposal_created",
        "remediation_audit_logs",
        ["proposal_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_rem_audit_proposal_created", table_name="remediation_audit_logs")
    op.drop_table("remediation_audit_logs")

    op.drop_index("ix_rem_exec_sim_status", table_name="remediation_executions")
    op.drop_table("remediation_executions")

    op.drop_index("ix_rem_proposals_investigation", table_name="remediation_proposals")
    op.drop_index("ix_rem_proposals_incident", table_name="remediation_proposals")
    op.drop_index("ix_rem_proposals_sim_status", table_name="remediation_proposals")
    op.drop_table("remediation_proposals")

    op.drop_index("ix_sim_state_run_svc", table_name="simulator_service_states")
    op.drop_table("simulator_service_states")
