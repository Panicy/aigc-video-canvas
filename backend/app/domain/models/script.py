"""剧本层：集 → 场 → 节拍。

节拍是分镜的锚点 —— 每个镜头必须认领连续节拍区间，换场必换镜。
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    CHAR,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin


class ScriptEpisode(Base, IdMixin, TimestampMixin):
    """一集。"""

    __tablename__ = "script_episode"

    project_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    episode_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    logline: Mapped[str] = mapped_column(Text, nullable=False, default="")
    target_duration_s: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # draft / reviewed / locked
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    # 角色设定：[{name, role, desc, prompt}]。写剧本时一并产出，
    # 画布用它铺「角色三视图」节点 —— 只靠 characters_json 里的名字出不了图
    cast_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # 道具清单：[{name, desc, prompt, scene_no}]。同上
    props_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    scenes: Mapped[list[ScriptScene]] = relationship(
        back_populates="episode",
        cascade="all, delete-orphan",
        order_by="ScriptScene.scene_no",
    )

    __table_args__ = (
        UniqueConstraint("project_id", "episode_no", name="uq_episode_no"),
        Index("ix_episode_project", "project_id"),
    )


class ScriptScene(Base, IdMixin, TimestampMixin):
    """一场。characters_json 存出场角色名列表；power_geometry 存权力几何。"""

    __tablename__ = "script_scene"

    episode_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("script_episode.id", ondelete="CASCADE"), nullable=False
    )
    scene_no: Mapped[int] = mapped_column(Integer, nullable=False)
    location: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    time_of_day: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    # 内景 / 外景
    int_ext: Mapped[str] = mapped_column(String(8), nullable=False, default="内景")
    # 上传剧本场头里的权威时码，如（30—65秒）。0, 0 表示原文未提供。
    source_start_s: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_end_s: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # sd-asset-engine 语义拆解后的母场景与子区域。location 始终保留原剧本场头，
    # asset_location 用于把「周记茶室 / 茶室门厅 / 茶室柜台」归到同一空间资产。
    asset_location: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    asset_zone: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    asset_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    dramatic_goal: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 权力几何：谁在上位、谁被压迫，用空间表达
    power_geometry: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 场景资产图的人工提示词。为空时由空间合同自动生成；画布回写时落这里，
    # 避免用户在画布里精修后，下次从项目同步又被默认提示词覆盖。
    asset_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    characters_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # 背景锚点库：[{"name": "林渊", "anchor": "身后青砖院墙"}] —— 每人身后最可辨识背景物
    # 「背景锚点锁」的数据来源（short-drama-director segment-splicing.md §背景锚点锁）
    bg_anchor_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")

    episode: Mapped[ScriptEpisode] = relationship(back_populates="scenes")
    beats: Mapped[list[ScriptBeat]] = relationship(
        back_populates="scene",
        cascade="all, delete-orphan",
        order_by="ScriptBeat.beat_no",
    )

    __table_args__ = (
        UniqueConstraint("episode_id", "scene_no", name="uq_scene_no"),
        Index("ix_scene_episode", "episode_id"),
    )


class ScriptBeat(Base, IdMixin, TimestampMixin):
    """一个节拍。kind 决定台词/动作/情绪三类。"""

    __tablename__ = "script_beat"

    scene_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("script_scene.id", ondelete="CASCADE"), nullable=False
    )
    beat_no: Mapped[int] = mapped_column(Integer, nullable=False)
    # action / dialogue / emotion
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="action")
    characters_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    dialogue: Mapped[str] = mapped_column(Text, nullable=False, default="")
    action: Mapped[str] = mapped_column(Text, nullable=False, default="")
    stage_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 按台词 3.5~6 字/秒倒推，不是拍脑袋
    est_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 语气位（法则19）：宣判 / 一字一顿 / 嘶吼 …
    tone: Mapped[str] = mapped_column(String(32), nullable=False, default="")

    scene: Mapped[ScriptScene] = relationship(back_populates="beats")

    __table_args__ = (
        UniqueConstraint("scene_id", "beat_no", name="uq_beat_no"),
        Index("ix_beat_scene", "scene_id"),
    )
