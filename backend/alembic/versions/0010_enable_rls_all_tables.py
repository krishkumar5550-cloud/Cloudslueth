"""enable row level security on all public tables

Revision ID: 0010_enable_rls_all_tables
Revises: 0009_role_requests_and_audit
Create Date: 2026-12-16 12:45:00.000000

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0010_enable_rls_all_tables"
down_revision: Union[str, Sequence[str], None] = "0009_role_requests_and_audit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PUBLIC_TABLES: tuple[str, ...] = (
    "alembic_version",
    "anomaly_evidence",
    "api_request_logs",
    "auth_tokens",
    "cloud_cost_records",
    "database_query_activity",
    "deployment_records",
    "detected_incidents",
    "detection_runs",
    "developer_commits",
    "ground_truth_incidents",
    "imported_datasets",
    "infrastructure_metrics",
    "investigation_evidence",
    "investigation_hypotheses",
    "investigation_reports",
    "investigation_tool_executions",
    "investigations",
    "permissions",
    "remediation_audit_logs",
    "remediation_executions",
    "remediation_proposals",
    "role_audit_logs",
    "role_permissions",
    "roles",
    "security_audit_logs",
    "simulation_runs",
    "simulator_service_states",
    "user_roles",
    "user_sessions",
    "users",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in PUBLIC_TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in PUBLIC_TABLES:
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
