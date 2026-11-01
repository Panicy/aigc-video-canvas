"""资产：图片/视频/音频/文本的统一登记表。

关键约束：只存 **相对 STORAGE_ROOT 的路径**，绝不存绝对路径 ——
换机器、换挂载点、迁移目录时数据库不用改。
远端 URL 一律带过期时间，前端只吃本地签名地址。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CHAR,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class Asset(Base, IdMixin, TimestampMixin):
    __tablename__ = "asset"

    project_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )

    # image / video / audio / text
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # upload（用户传的）/ generated（模型产的）/ derived（截帧、拼接等派生）
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="upload")
    # character / scene / prop / keyframe / segment_video / bgm / other
    role: Mapped[str] = mapped_column(String(24), nullable=False, default="other")

    name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    mime: Mapped[str] = mapped_column(String(96), nullable=False, default="")
    ext: Mapped[str] = mapped_column(String(12), nullable=False, default="")
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False, default="")

    # 相对路径，如 assets/2026/10/01M5.../xxx.png
    rel_path: Mapped[str] = mapped_column(String(512), nullable=False)
    thumb_rel_path: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # 七段式锚点，如 @CHR-001 / @SCN-001 / @PRP-001
    anchor_code: Mapped[str | None] = mapped_column(String(24), nullable=True)

    # 挂到哪个对象上：shot（分镜图）/ segment（段成片）/ project（通用素材）
    target_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    target_id: Mapped[str | None] = mapped_column(CHAR(26), nullable=True)

    # 由哪个生成任务产出（upload 的为空）
    task_id: Mapped[str | None] = mapped_column(CHAR(26), nullable=True)

    # 生成物的远端地址，仅作溯源；过期后不再使用
    remote_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    remote_expires_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)

    meta_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    # ready / deleted
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="ready")

    __table_args__ = (
        Index("ix_asset_project_kind", "project_id", "kind"),
        Index("ix_asset_project_role", "project_id", "role"),
        Index("ix_asset_target", "target_kind", "target_id"),
        Index("ix_asset_sha", "sha256"),
        Index("ix_asset_anchor", "project_id", "anchor_code"),
    )

    @property
    def is_image(self) -> bool:
        return self.kind == "image"


def asset_text_preview(text: str, limit: int = 2000) -> str:
    return text[:limit]
