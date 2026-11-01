"""project episode count

短剧项目建的时候就得定集数（"40 集竖剧"是这类项目的默认形态）。
放在 project 表上而不是锁里：集数是排产信息，不是七道锁的创作约束。

Revision ID: d4f7c2a1b3e8
Revises: c8f1a2d4e6b9
Create Date: 2026-10-30 12:35:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd4f7c2a1b3e8'
down_revision: Union[str, None] = 'c8f1a2d4e6b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # server_default 兜底：老项目插入这列时不会是 NULL，代码里当 0（未设定）处理
    op.add_column(
        'project',
        sa.Column('episode_count', sa.Integer(), nullable=False, server_default='0'),
    )


def downgrade() -> None:
    op.drop_column('project', 'episode_count')
