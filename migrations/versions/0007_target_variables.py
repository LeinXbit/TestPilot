"""stage5 target variables

Revision ID: 0007_target_variables
Revises: 0006_reliability_metadata
Create Date: 2026-12-30 12:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0007_target_variables"
down_revision: Union[str, None] = "0006_reliability_metadata"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("test_targets", schema=None) as batch_op:
        batch_op.add_column(sa.Column("variables_json", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    with op.batch_alter_table("test_targets", schema=None) as batch_op:
        batch_op.drop_column("variables_json")