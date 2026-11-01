"""episode cast and props

剧本里补两份结构化设定：角色（cast）与道具（props）。
没有它们，画布只能按 characters_json 里的名字铺节点，拼不出可用的出图提示词。

Revision ID: c8f1a2d4e6b9
Revises: b3545f4e2a9a
Create Date: 2026-10-30 11:40:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c8f1a2d4e6b9'
down_revision: Union[str, None] = 'b3545f4e2a9a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('script_episode', sa.Column('cast_json', sa.JSON(), nullable=True))
    op.add_column('script_episode', sa.Column('props_json', sa.JSON(), nullable=True))
    # 老数据补空数组：SQLModel 的 default=list 只在插入时生效，已存在的行是 NULL，
    # 代码里对 None 做 len()/迭代会炸
    op.execute("UPDATE script_episode SET cast_json = JSON_ARRAY() WHERE cast_json IS NULL")
    op.execute("UPDATE script_episode SET props_json = JSON_ARRAY() WHERE props_json IS NULL")


def downgrade() -> None:
    op.drop_column('script_episode', 'props_json')
    op.drop_column('script_episode', 'cast_json')
