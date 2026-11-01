"""价格表：按 provider + model + 档位定价。

单价写进库而不是硬编码，因为供应商调价、上新品都不该发版。
`code` 唯一，形如 `xibapi:gpt-image-2:1K`。
"""

from __future__ import annotations

from sqlalchemy import Boolean, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class PriceRule(Base, IdMixin, TimestampMixin):
    __tablename__ = "price_rule"

    code: Mapped[str] = mapped_column(String(96), nullable=False, unique=True)

    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(48), nullable=False)
    # image / video
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    # image 按张 / second 按秒
    unit: Mapped[str] = mapped_column(String(12), nullable=False, default="image")

    # 档位标签，仅用于展示与匹配（如 1K / 2K / 768P）
    tier: Mapped[str] = mapped_column(String(24), nullable=False, default="")

    points: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    note: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    __table_args__ = (Index("ix_price_lookup", "provider", "model", "kind", "tier"),)
