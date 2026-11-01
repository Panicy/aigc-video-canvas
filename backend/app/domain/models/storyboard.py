"""分镜层：段 → 镜。

段 = 一次视频生成（时长服从当前视频模型；MiniMax H3 最大 15s），与画布视频节点 1:1。
镜 = 段内 2~5s 的切，不单独占画布节点（否则 20 段 × 4 镜 = 80 节点，画布会炸）。
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    CHAR,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin


class StoryboardSegment(Base, IdMixin, TimestampMixin):
    """一个生成段。"""

    __tablename__ = "storyboard_segment"

    scene_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("script_scene.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    segment_no: Mapped[int] = mapped_column(Integer, nullable=False)

    # 节拍认领区间（beat_no 闭区间），换场必换镜
    beat_start: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    beat_end: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    target_duration_s: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 生成参数快照（继承项目锁，可按段覆盖）
    splice_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    model: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    resolution: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    ratio: Mapped[str] = mapped_column(String(16), nullable=False, default="")

    # 七段式结构化结果（编译产物另存，便于手改）
    seven_seg_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # ok / warn / fail / stale
    qc_status: Mapped[str] = mapped_column(String(16), nullable=False, default="stale")

    # 画布节点引用（P2 画布接入后回填）
    node_ref: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)

    # 已生成的段成片（视频资产）。同一段多次生成时以最后一次为准。
    render_asset_id: Mapped[str | None] = mapped_column(CHAR(26), nullable=True)

    shots: Mapped[list[StoryboardShot]] = relationship(
        back_populates="segment",
        cascade="all, delete-orphan",
        order_by="StoryboardShot.shot_no",
    )

    __table_args__ = (
        UniqueConstraint("scene_id", "segment_no", name="uq_segment_no"),
        Index("ix_segment_scene", "scene_id"),
        Index("ix_segment_project", "project_id"),
    )


class StoryboardShot(Base, IdMixin, TimestampMixin):
    """一个镜头。机位三要素是枚举，才能做校验。"""

    __tablename__ = "storyboard_shot"

    segment_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("storyboard_segment.id", ondelete="CASCADE"), nullable=False
    )
    shot_no: Mapped[int] = mapped_column(Integer, nullable=False)

    beat_start: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    beat_end: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    duration_s: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False, default=2)

    # ---- 机位三要素（权威：camera-specs-15rules.md）----
    shot_size: Mapped[str] = mapped_column(String(32), nullable=False, default="中景")
    camera_view: Mapped[str] = mapped_column(String(32), nullable=False, default="斜角30-60°")
    camera_move: Mapped[str] = mapped_column(String(32), nullable=False, default="固定")

    # 首镜锚定的具名主体（法则21/23：禁并列主体，禁悬空代词）
    anchor_character: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # 老李分镜合同中的表演层与叙事层。此前只在智能体返回时校验，落库时丢失，
    # 导致最终投喂稿无法继承表情、重音与状态变化。
    narrative_function: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expression: Mapped[str] = mapped_column(Text, nullable=False, default="")
    emphasis: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    state_before: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state_after: Mapped[str] = mapped_column(Text, nullable=False, default="")
    action: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sound: Mapped[str] = mapped_column(Text, nullable=False, default="")
    dialogue: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 语气位（法则19）与光影位
    tone: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    light: Mapped[str] = mapped_column(Text, nullable=False, default="")

    keyframe_asset_id: Mapped[str | None] = mapped_column(CHAR(26), nullable=True)

    segment: Mapped[StoryboardSegment] = relationship(back_populates="shots")

    __table_args__ = (
        UniqueConstraint("segment_id", "shot_no", name="uq_shot_no"),
        Index("ix_shot_segment", "segment_id"),
    )
