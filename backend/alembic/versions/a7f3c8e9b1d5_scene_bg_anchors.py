"""scene bg anchors

给每场加一份「背景锚点库」：[{"name": "林渊", "anchor": "身后青砖院墙"}]。
背景锚点锁（人相对背景不动）的数据来源，编译期据此写进站位声明与末镜行。

Revision ID: a7f3c8e9b1d5
Revises: d4f7c2a1b3e8
Create Date: 2026-10-30 14:20:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7f3c8e9b1d5'
down_revision: Union[str, None] = 'd4f7c2a1b3e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('script_scene', sa.Column('bg_anchor_json', sa.JSON(), nullable=True))
    # 老数据补空数组：SQLModel 的 default=list 只在插入时生效，已存在的行是 NULL
    op.execute("UPDATE script_scene SET bg_anchor_json = JSON_ARRAY() WHERE bg_anchor_json IS NULL")


def downgrade() -> None:
    op.drop_column('script_scene', 'bg_anchor_json')
