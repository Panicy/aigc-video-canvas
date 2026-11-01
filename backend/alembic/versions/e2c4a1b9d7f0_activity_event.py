"""persistent project activity events

Revision ID: e2c4a1b9d7f0
Revises: a7f3c8e9b1d5
Create Date: 2026-10-31 22:45:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e2c4a1b9d7f0"
down_revision: Union[str, None] = "a7f3c8e9b1d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "activity_event",
        sa.Column("project_id", sa.CHAR(length=26), nullable=False),
        sa.Column("category", sa.String(length=16), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("meta_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=3), nullable=False),
        sa.Column("id", sa.CHAR(length=26), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_activity_project_created", "activity_event", ["project_id", "created_at"]
    )
    op.create_index(
        "ix_activity_project_category", "activity_event", ["project_id", "category"]
    )


def downgrade() -> None:
    op.drop_index("ix_activity_project_category", table_name="activity_event")
    op.drop_index("ix_activity_project_created", table_name="activity_event")
    op.drop_table("activity_event")
