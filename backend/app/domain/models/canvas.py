"""画布：整份 JSON 落一列，不拆节点表。

取舍理由：
- 一份 200 节点的画布约 200KB，单次 UPDATE 原子落盘，不需要事务协调多行
- 画布本质是「布局 + 参数」，跨节点查询价值很低；
  真正要查的是「哪个视频节点绑了哪个段」→ 由 `generation_task` 与
  `storyboard_segment.node_ref` 这两个索引承担
- 与 ToonFlow 的 `画布1.json` 能 1:1 无损互转，拆表反而要来回拼

并发用 `head_revision` 乐观锁：保存时带 base_revision，不匹配就 409 并回读最新，
前端提示「别人改过了」而不是静默覆盖。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, CHAR, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class Canvas(Base, IdMixin, TimestampMixin):
    __tablename__ = "canvas"

    project_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="画布")

    # {schema_version, nodes:[...], edges:[...], viewport:{x,y,zoom}}
    doc_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    head_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    node_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    edge_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 从哪来：blank / toonflow_import / from_episode
    origin: Mapped[str] = mapped_column(String(24), nullable=False, default="blank")
    last_saved_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)

    __table_args__ = (
        Index("ix_canvas_project", "project_id", "created_at"),
        Index("ix_canvas_owner", "owner_id"),
    )


class CanvasVersion(Base, IdMixin, TimestampMixin):
    """版本快照。每次「保存」前把上一版存下来，恢复就是读它再写回。"""

    __tablename__ = "canvas_version"

    canvas_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("canvas.id", ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    doc_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    node_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    edge_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # auto / manual / restore / import
    note: Mapped[str] = mapped_column(String(160), nullable=False, default="auto")
    created_by: Mapped[str | None] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        Index("ix_canvas_version_canvas", "canvas_id", "revision"),
    )
