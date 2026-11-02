"""store scene asset semantic grouping

Revision ID: f7c5d2a8b4e1
Revises: e6b4a9c2d1f7
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f7c5d2a8b4e1"
down_revision: Union[str, None] = "e6b4a9c2d1f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # MySQL 旧版本不允许 TEXT 使用空字符串 DEFAULT。先 nullable 添加、回填，再收紧。
    # 同时按列检查，兼容非事务 DDL 在前一次迁移中途失败后留下的部分列。
    bind = op.get_bind()
    existing = {column["name"] for column in sa.inspect(bind).get_columns("script_scene")}
    if "asset_location" not in existing:
        op.add_column(
            "script_scene",
            sa.Column("asset_location", sa.String(length=128), nullable=False, server_default=""),
        )
    if "asset_zone" not in existing:
        op.add_column(
            "script_scene",
            sa.Column("asset_zone", sa.String(length=128), nullable=False, server_default=""),
        )
    if "asset_description" not in existing:
        op.add_column(
            "script_scene",
            sa.Column("asset_description", sa.Text(), nullable=True),
        )
        op.execute(sa.text("UPDATE script_scene SET asset_description = '' WHERE asset_description IS NULL"))
        op.alter_column(
            "script_scene",
            "asset_description",
            existing_type=sa.Text(),
            nullable=False,
        )


def downgrade() -> None:
    op.drop_column("script_scene", "asset_description")
    op.drop_column("script_scene", "asset_zone")
    op.drop_column("script_scene", "asset_location")
