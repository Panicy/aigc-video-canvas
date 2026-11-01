"""积分账务。

并发安全靠三层：
1. `SELECT ... FOR UPDATE` 锁住账户那一行，同一用户的扣减串行化；
2. 表上 `CHECK (available >= 0)` 兜底，应用层漏了也写不进去；
3. 流水表 `idempotency_key` 唯一，重复提交不会二次扣分。

状态机：reserve（预占） → settle（按实际结算，退差额） 或 release（失败全额退回）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.domain.models.point import PointAccount, PointLedger
from app.errors import AppError


class InsufficientPoints(AppError):
    code = "insufficient_points"
    http_status = 402


async def ensure_account(session: AsyncSession, user_id: str) -> PointAccount:
    account = await session.get(PointAccount, user_id)
    if account is None:
        account = PointAccount(user_id=user_id, available=0, frozen=0)
        session.add(account)
        await session.flush()
    return account


async def _locked_account(session: AsyncSession, user_id: str) -> PointAccount:
    """行锁读取。必须在一个显式事务里调用，否则锁立刻释放。"""
    account = await session.scalar(
        select(PointAccount).where(PointAccount.user_id == user_id).with_for_update()
    )
    if account is None:
        await ensure_account(session, user_id)
        account = await session.scalar(
            select(PointAccount).where(PointAccount.user_id == user_id).with_for_update()
        )
    assert account is not None
    return account


def _write_ledger(
    session: AsyncSession,
    account: PointAccount,
    *,
    kind: str,
    delta_available: int,
    delta_frozen: int,
    note: str,
    task_id: str | None = None,
    operator_id: str | None = None,
    idempotency_key: str | None = None,
) -> PointLedger:
    entry = PointLedger(
        user_id=account.user_id,
        task_id=task_id,
        kind=kind,
        delta_available=delta_available,
        delta_frozen=delta_frozen,
        balance_available=account.available,
        balance_frozen=account.frozen,
        note=note[:255],
        operator_id=operator_id,
        idempotency_key=idempotency_key,
    )
    session.add(entry)
    return entry


async def reserve(
    session: AsyncSession,
    user_id: str,
    points: int,
    *,
    task_id: str,
    note: str = "",
) -> int:
    """预占积分。返回实际预占数（= points）。余额不足直接拒绝，不排队。"""
    if points <= 0:
        return 0
    account = await _locked_account(session, user_id)
    if account.available < points:
        raise InsufficientPoints(
            f"积分不足：需要 {points}，可用 {account.available}",
            detail={"required": points, "available": account.available},
            hint="联系管理员充值，或换更便宜的模型档位",
        )
    account.available -= points
    account.frozen += points
    account.updated_at = utcnow()
    _write_ledger(
        session,
        account,
        kind="reserve",
        delta_available=-points,
        delta_frozen=points,
        note=note or "生成任务预占",
        task_id=task_id,
        idempotency_key=f"reserve:{task_id}",
    )
    await session.flush()
    return points


async def settle(
    session: AsyncSession,
    user_id: str,
    *,
    task_id: str,
    reserved: int,
    actual: int,
    note: str = "",
) -> dict[str, int]:
    """结算：按实际消耗扣，差额退回可用余额。"""
    account = await _locked_account(session, user_id)

    # 实际可能比预占少（比如按秒计费取整），也可能略多 —— 多的部分从可用里补，补不满就以可用为限
    over = max(0, actual - reserved)
    chargeable_over = min(over, account.available)
    refund = max(0, reserved - actual)

    account.frozen = max(0, account.frozen - reserved)
    account.available = account.available + refund - chargeable_over
    account.lifetime_consumed += reserved + chargeable_over
    account.updated_at = utcnow()

    _write_ledger(
        session,
        account,
        kind="settle",
        delta_available=refund - chargeable_over,
        delta_frozen=-reserved,
        note=note or f"结算 {reserved + chargeable_over} 点",
        task_id=task_id,
        idempotency_key=f"settle:{task_id}",
    )
    await session.flush()
    return {"charged": reserved + chargeable_over, "refunded": refund}


async def release(
    session: AsyncSession,
    user_id: str,
    *,
    task_id: str,
    reserved: int,
    note: str = "",
) -> int:
    """失败/取消时全额释放预占。"""
    if reserved <= 0:
        return 0
    account = await _locked_account(session, user_id)
    account.frozen = max(0, account.frozen - reserved)
    account.available += reserved
    account.updated_at = utcnow()
    _write_ledger(
        session,
        account,
        kind="refund",
        delta_available=reserved,
        delta_frozen=-reserved,
        note=note or "任务失败退回预占",
        task_id=task_id,
        idempotency_key=f"refund:{task_id}",
    )
    await session.flush()
    return reserved


async def recharge(
    session: AsyncSession,
    user_id: str,
    points: int,
    *,
    operator_id: str | None = None,
    note: str = "",
    idempotency_key: str | None = None,
) -> PointAccount:
    if points == 0:
        return await ensure_account(session, user_id)
    account = await _locked_account(session, user_id)
    account.available += points
    if points > 0:
        account.lifetime_recharged += points
    account.updated_at = utcnow()
    _write_ledger(
        session,
        account,
        kind="recharge" if points > 0 else "adjust",
        delta_available=points,
        delta_frozen=0,
        note=note or ("管理员充值" if points > 0 else "人工调账"),
        operator_id=operator_id,
        idempotency_key=idempotency_key,
    )
    try:
        await session.flush()
    except IntegrityError as exc:  # 幂等键撞车，说明这笔已经记过
        await session.rollback()
        raise AppError("该笔充值已处理过", code="duplicate_recharge", http_status=409) from exc
    return account


async def balance(session: AsyncSession, user_id: str) -> dict[str, Any]:
    account = await ensure_account(session, user_id)
    # 账户可能是这次请求新建的，必须落地，否则下次读还是空
    await session.commit()
    return {
        "available": account.available,
        "frozen": account.frozen,
        "lifetime_recharged": account.lifetime_recharged,
        "lifetime_consumed": account.lifetime_consumed,
    }


async def list_ledger(
    session: AsyncSession, user_id: str, limit: int = 50
) -> list[PointLedger]:
    rows = await session.scalars(
        select(PointLedger)
        .where(PointLedger.user_id == user_id)
        .order_by(PointLedger.created_at.desc())
        .limit(limit)
    )
    return list(rows)


def ledger_out(e: PointLedger) -> dict[str, Any]:
    return {
        "id": e.id,
        "kind": e.kind,
        "task_id": e.task_id,
        "delta_available": e.delta_available,
        "delta_frozen": e.delta_frozen,
        "balance_available": e.balance_available,
        "balance_frozen": e.balance_frozen,
        "note": e.note,
        "created_at": e.created_at.isoformat(),
    }
