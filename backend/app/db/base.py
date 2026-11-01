"""SQLAlchemy 声明基类与通用列。"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import CHAR, DateTime
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.utils.ids import new_id


def utcnow() -> datetime:
    """返回 naive UTC 时间，与 MySQL DATETIME(3) 对齐。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class IdMixin:
    id: Mapped[str] = mapped_column(CHAR(26), primary_key=True, default=new_id)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(3), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), default=utcnow, onupdate=utcnow, nullable=False
    )
