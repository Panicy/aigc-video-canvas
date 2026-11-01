"""生成任务：图/视频共用的持久化队列。

为什么不用 Redis/Celery：单机环境多一套中间件是纯负担。
任务落在 MySQL 里，`FOR UPDATE SKIP LOCKED` 取活，进程重启后天然可恢复。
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


class GenerationTask(Base, IdMixin, TimestampMixin):
    __tablename__ = "generation_task"

    project_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )

    # image / video
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(48), nullable=False, default="")

    # queued 待提交 / submitted 已提交待轮询 / running 供应商处理中
    # succeeded / failed / cancelled 为终态
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")

    target_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    target_id: Mapped[str | None] = mapped_column(CHAR(26), nullable=True)

    prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    params_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # 参考图资产 ID 列表（图生图 / 首尾帧）
    ref_asset_ids: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)

    provider_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # 同节点同参数在窗口内复用同一任务，避免 Agent 重试烧钱
    idempotency_key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)

    points_estimated: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    points_reserved: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    points_settled: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    asset_id: Mapped[str | None] = mapped_column(CHAR(26), nullable=True)

    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 租约：worker 认领后占住任务，到期自动可被重新认领（进程崩了也不会永久卡住）
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    # 超过这个时间还没终态就强制判失败并退款，防任务永久悬空
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)

    # 来源画布节点（P2 之前的兼容字段，先留）
    node_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_via: Mapped[str] = mapped_column(String(16), nullable=False, default="ui")

    __table_args__ = (
        Index("ix_task_queue", "status", "created_at"),
        Index("ix_task_owner", "owner_id", "created_at"),
        Index("ix_task_project", "project_id", "created_at"),
        Index("ix_task_target", "target_kind", "target_id"),
        Index("ix_task_provider", "provider_task_id"),
    )

    @property
    def is_terminal(self) -> bool:
        return self.status in ("succeeded", "failed", "cancelled")
