"""phase1 execution attempt and unknown-result state

Revision ID: 0003_execution_state
Revises: 0002_phase1_cases
Create Date: 2026-12-28 10:30:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_execution_state"
down_revision: Union[str, None] = "0002_phase1_cases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("executions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"))
        batch_op.add_column(sa.Column("request_state", sa.String(length=24), nullable=False, server_default="not_sent"))
        batch_op.add_column(sa.Column("result_unknown", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("idempotency_key", sa.String(length=120), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("executions", schema=None) as batch_op:
        batch_op.drop_column("idempotency_key")
        batch_op.drop_column("result_unknown")
        batch_op.drop_column("request_state")
        batch_op.drop_column("attempt")