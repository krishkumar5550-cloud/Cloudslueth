"""add dataset ownership and mapping

Revision ID: 0007_dataset_ownership_and_mapping
Revises: 0006_add_real_dataset_metadata
Create Date: 2026-12-14 13:10:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_dataset_ownership"
down_revision: Union[str, Sequence[str], None] = "0006_add_real_dataset_metadata"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("simulation_runs") as batch_op:
        batch_op.add_column(sa.Column("owner_user_id", sa.Uuid(), nullable=True))
        batch_op.create_index("ix_simulation_runs_owner_user_id", ["owner_user_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_simulation_runs_owner_user_id",
            "users",
            ["owner_user_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("imported_datasets") as batch_op:
        batch_op.add_column(sa.Column("owner_user_id", sa.Uuid(), nullable=True))
        batch_op.create_index("ix_imported_datasets_owner_user_id", ["owner_user_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_imported_datasets_owner_user_id",
            "users",
            ["owner_user_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("imported_datasets") as batch_op:
        batch_op.drop_constraint("fk_imported_datasets_owner_user_id", type_="foreignkey")
        batch_op.drop_index("ix_imported_datasets_owner_user_id")
        batch_op.drop_column("owner_user_id")

    with op.batch_alter_table("simulation_runs") as batch_op:
        batch_op.drop_constraint("fk_simulation_runs_owner_user_id", type_="foreignkey")
        batch_op.drop_index("ix_simulation_runs_owner_user_id")
        batch_op.drop_column("owner_user_id")
