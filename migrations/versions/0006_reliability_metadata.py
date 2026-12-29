"""stage4 approval idempotency and defect dedup metadata

Revision ID: 0006_reliability_metadata
Revises: 0005_step_execution
Create Date: 2026-12-29 12:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0006_reliability_metadata"
down_revision: Union[str, None] = "0005_step_execution"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("tasks", schema=None) as batch_op:
        batch_op.add_column(sa.Column("approval_status", sa.String(length=20), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("approved_at", sa.DateTime(), nullable=True))
    with op.batch_alter_table("defects", schema=None) as batch_op:
        batch_op.add_column(sa.Column("fingerprint", sa.String(length=120), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("related_case_keys_json", sa.JSON(), nullable=False, server_default="[]"))
        batch_op.add_column(sa.Column("occurrence_count", sa.Integer(), nullable=False, server_default="1"))
        batch_op.create_index("ix_defects_fingerprint", ["fingerprint"])


def downgrade() -> None:
    with op.batch_alter_table("defects", schema=None) as batch_op:
        batch_op.drop_index("ix_defects_fingerprint")
        batch_op.drop_column("occurrence_count")
        batch_op.drop_column("related_case_keys_json")
        batch_op.drop_column("fingerprint")
    with op.batch_alter_table("tasks", schema=None) as batch_op:
        batch_op.drop_column("approved_at")
        batch_op.drop_column("approval_status")