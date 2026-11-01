"""项目：七道锁挂在项目上，锁完才允许进入剧本层。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, CHAR, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class Project(Base, IdMixin, TimestampMixin):
    __tablename__ = "project"

    owner_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 项目级故事总纲：完整因果、阶段推进、人物关系与结局方向。
    # 它位于「选题」和「分集大纲」之间，后续正文必须以它为全剧约束。
    story_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # draft = 锁未齐，locked = 七锁已冻结，archived = 归档
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")

    # 七道锁（〇·0 / 〇·1 / A / B / C / D / I）
    locks_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    locks_locked_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 成片目标时长（秒），用于多段任务判定式
    target_duration_s: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 计划集数（短剧项目用）。0 = 未设定 / 不限；建项目时用户在向导里亲手选
    episode_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        Index("ix_project_owner", "owner_id"),
        Index("ix_project_status", "status"),
    )
