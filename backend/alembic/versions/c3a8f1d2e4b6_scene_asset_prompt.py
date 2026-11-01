"""add scene asset prompt for canvas sync

Revision ID: c3a8f1d2e4b6
Revises: d91a7e4c2f10
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3a8f1d2e4b6"
down_revision: Union[str, None] = "d91a7e4c2f10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("script_scene", sa.Column("asset_prompt", sa.Text(), nullable=True))
    op.execute("UPDATE script_scene SET asset_prompt = '' WHERE asset_prompt IS NULL")
    op.alter_column(
        "script_scene",
        "asset_prompt",
        existing_type=sa.Text(),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("script_scene", "asset_prompt")
