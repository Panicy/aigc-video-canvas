"""storyboard shot performance fields

Revision ID: d91a7e4c2f10
Revises: f4b8d2c6e1a0
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d91a7e4c2f10"
down_revision: Union[str, None] = "f4b8d2c6e1a0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # MySQL 不允许 TEXT 带 DEFAULT。先以 nullable 方式加列，回填存量数据，再收紧。
    columns = (
        ("narrative_function", sa.Text()),
        ("expression", sa.Text()),
        ("emphasis", sa.String(length=64)),
        ("state_before", sa.Text()),
        ("state_after", sa.Text()),
    )
    for name, type_ in columns:
        op.add_column("storyboard_shot", sa.Column(name, type_, nullable=True))
        op.execute(sa.text(f"UPDATE storyboard_shot SET {name} = '' WHERE {name} IS NULL"))
        op.alter_column("storyboard_shot", name, existing_type=type_, nullable=False)


def downgrade() -> None:
    op.drop_column("storyboard_shot", "state_after")
    op.drop_column("storyboard_shot", "state_before")
    op.drop_column("storyboard_shot", "emphasis")
    op.drop_column("storyboard_shot", "expression")
    op.drop_column("storyboard_shot", "narrative_function")
