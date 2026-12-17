"""add requested_role, role_request_status, security_audit_logs, and sync RBAC

Revision ID: 0009_role_requests_and_audit
Revises: 0008_auth_verify_reset_audit
Create Date: 2026-12-14 16:40:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009_role_requests_and_audit"
down_revision: Union[str, Sequence[str], None] = "0008_auth_verify_reset_audit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("requested_role", sa.String(length=40), nullable=False, server_default="viewer")
        )
        batch_op.add_column(
            sa.Column(
                "role_request_status",
                sa.String(length=20),
                nullable=False,
                server_default="NOT_REQUIRED",
            )
        )
        batch_op.create_check_constraint(
            "ck_users_requested_role",
            "requested_role IN ('viewer', 'operator', 'admin')",
        )
        batch_op.create_check_constraint(
            "ck_users_role_request_status",
            "role_request_status IN ('NOT_REQUIRED', 'PENDING', 'APPROVED', 'REJECTED')",
        )

    op.create_table(
        "security_audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("actor_email", sa.String(length=255), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_record", sa.String(length=255), nullable=False),
        sa.Column("result", sa.String(length=32), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("detail", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_security_audit_logs_created_at", "security_audit_logs", ["created_at"])
    op.create_index("ix_security_audit_logs_action", "security_audit_logs", ["action"])

    # Remove remediation:approve from operator role if previously seeded
    op.execute(
        """
        DELETE FROM role_permissions
        WHERE role_id IN (SELECT id FROM roles WHERE name = 'operator')
          AND permission_id IN (SELECT id FROM permissions WHERE name = 'remediation:approve')
        """
    )


def downgrade() -> None:
    op.drop_index("ix_security_audit_logs_action", table_name="security_audit_logs")
    op.drop_index("ix_security_audit_logs_created_at", table_name="security_audit_logs")
    op.drop_table("security_audit_logs")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("ck_users_role_request_status", type_="check")
        batch_op.drop_constraint("ck_users_requested_role", type_="check")
        batch_op.drop_column("role_request_status")
        batch_op.drop_column("requested_role")
