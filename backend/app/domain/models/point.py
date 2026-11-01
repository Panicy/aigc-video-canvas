"""积分账户与流水。

PointAccount 一行锁死一个账户 —— 并发扣减靠 `SELECT ... FOR UPDATE` + CHECK(available>=0) 双保险。
每次账户变动必须写一条 PointLedger，否则对账时无据可查。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, utcnow


class PointAccount(Base):
    """一个用户一行，行锁即账户锁 —— 防超卖的关键。"""

    __tablename__ = "point_account"

    user_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    available: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    frozen: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    lifetime_recharged: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    lifetime_consumed: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(3), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint("available >= 0", name="ck_point_available_nonneg"),
        CheckConstraint("frozen >= 0", name="ck_point_frozen_nonneg"),
    )


class PointLedger(Base, IdMixin):
    """积分流水。kind 决定语义，delta 之和必须与账户变动一致。"""

    __tablename__ = "point_ledger"

    user_id: Mapped[str] = mapped_column(
        CHAR(26), ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    # 关联任务（充值/调账为空）
    task_id: Mapped[str | None] = mapped_column(CHAR(26), nullable=True)

    # recharge 充值 / reserve 预占 / settle 结算 / refund 释放退回 / adjust 人工调账
    kind: Mapped[str] = mapped_column(String(16), nullable=False)

    delta_available: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    delta_frozen: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    # 变更后的余额快照，方便直接对账不用累加
    balance_available: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    balance_frozen: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    note: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    operator_id: Mapped[str | None] = mapped_column(CHAR(26), nullable=True)

    # 幂等键：同一个任务同一种流水只能写一次
    idempotency_key: Mapped[str | None] = mapped_column(String(96), nullable=True, unique=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(3), default=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_ledger_user", "user_id", "created_at"),
        Index("ix_ledger_task", "task_id"),
        Index("ix_ledger_kind", "kind", "created_at"),
    )
