"""phase3 multi-step execution evidence per case

Revision ID: 0005_step_execution
Revises: 0004_business_analysis
Create Date: 2026-12-29 10:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_step_execution"
down_revision: Union[str, None] = "0004_business_analysis"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("executions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("steps_json", sa.JSON(), nullable=False, server_default="[]"))
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.add_column(sa.Column("steps_json", sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("test_cases", schema=None) as batch_op:
        batch_op.drop_column("steps_json")
    with op.batch_alter_table("executions", schema=None) as batch_op:
        batch_op.drop_column("steps_json")