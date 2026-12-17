"""add real dataset metadata

Revision ID: 0006_add_real_dataset_metadata
Revises: 0005_create_auth_rbac_tables
Create Date: 2026-12-14 12:40:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_add_real_dataset_metadata"
down_revision: Union[str, Sequence[str], None] = "0005_create_auth_rbac_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "simulation_runs",
        sa.Column(
            "data_source_type",
            sa.String(length=32),
            nullable=False,
            server_default="synthetic",
        ),
    )
    op.add_column(
        "simulation_runs",
        sa.Column("source_dataset_name", sa.String(length=120), nullable=True),
    )

    op.create_table(
        "imported_datasets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_format", sa.String(length=64), nullable=False),
        sa.Column("source_provider", sa.String(length=80), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("rows_read", sa.Integer(), nullable=False),
        sa.Column("rows_imported", sa.Integer(), nullable=False),
        sa.Column("rows_skipped", sa.Integer(), nullable=False),
        sa.Column("sample_every_n", sa.Integer(), nullable=False),
        sa.Column("max_rows", sa.Integer(), nullable=False),
        sa.Column("bucket_minutes", sa.Integer(), nullable=False),
        sa.Column("service_filter", sa.String(length=255), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("provenance_notes", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_imported_datasets_status", "imported_datasets", ["status"], unique=False)
    op.create_index("ix_imported_datasets_created_at", "imported_datasets", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_imported_datasets_created_at", table_name="imported_datasets")
    op.drop_index("ix_imported_datasets_status", table_name="imported_datasets")
    op.drop_table("imported_datasets")
    op.drop_column("simulation_runs", "source_dataset_name")
    op.drop_column("simulation_runs", "data_source_type")
