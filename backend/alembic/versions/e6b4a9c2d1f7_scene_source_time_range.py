"""preserve screenplay scene time ranges

Revision ID: e6b4a9c2d1f7
Revises: c3a8f1d2e4b6
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e6b4a9c2d1f7"
down_revision: Union[str, None] = "c3a8f1d2e4b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "script_scene",
        sa.Column("source_start_s", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "script_scene",
        sa.Column("source_end_s", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("script_scene", "source_end_s")
    op.drop_column("script_scene", "source_start_s")
