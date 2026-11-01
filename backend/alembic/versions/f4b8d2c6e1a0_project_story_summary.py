"""add project story summary

Revision ID: f4b8d2c6e1a0
Revises: e2c4a1b9d7f0
Create Date: 2026-10-31 23:20:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f4b8d2c6e1a0"
down_revision: Union[str, None] = "e2c4a1b9d7f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 旧版 MySQL 不允许 TEXT 带 DEFAULT：先可空建列，回填后再收紧。
    op.add_column("project", sa.Column("story_summary", sa.Text(), nullable=True))
    op.execute("UPDATE project SET story_summary = '' WHERE story_summary IS NULL")
    op.alter_column(
        "project",
        "story_summary",
        existing_type=sa.Text(),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("project", "story_summary")
