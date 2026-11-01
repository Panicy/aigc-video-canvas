"""计费路由：余额、流水、管理员充值与调价。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Query
from sqlalchemy import func, select

from app.deps import AdminUser, CurrentUser, SessionDep
from app.domain.models.point import PointAccount
from app.domain.models.user import AppUser
from app.domain.services import billing_service, pricing_service
from app.errors import NotFound, ValidationError

router = APIRouter(tags=["billing"])


@router.get("/billing/balance")
async def balance(user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    return await billing_service.balance(session, user.id)


@router.get("/billing/ledger")
async def ledger(
    user: CurrentUser,
    session: SessionDep,
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    rows = await billing_service.list_ledger(session, user.id, limit=limit)
    return {"total": len(rows), "items": [billing_service.ledger_out(r) for r in rows]}


# ---------------- 管理员 ----------------


@router.get("/admin/users")
async def admin_users(
    admin: AdminUser,
    session: SessionDep,
    keyword: str | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    stmt = select(AppUser, PointAccount).join(
        PointAccount, PointAccount.user_id == AppUser.id, isouter=True
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where((AppUser.email.like(like)) | (AppUser.display_name.like(like)))
    stmt = stmt.order_by(AppUser.created_at.desc()).limit(limit)

    rows = await session.execute(stmt)
    items = []
    for user_row, account in rows:
        items.append(
            {
                "id": user_row.id,
                "email": user_row.email,
                "display_name": user_row.display_name,
                "role": user_row.role,
                "is_active": user_row.is_active,
                "points": {
                    "available": account.available if account else 0,
                    "frozen": account.frozen if account else 0,
                    "lifetime_recharged": account.lifetime_recharged if account else 0,
                    "lifetime_consumed": account.lifetime_consumed if account else 0,
                },
                "created_at": user_row.created_at.isoformat(),
            }
        )
    total = await session.scalar(select(func.count()).select_from(AppUser)) or 0
    return {"total": int(total), "items": items}


@router.post("/admin/users/{user_id}/recharge")
async def admin_recharge(
    user_id: str,
    admin: AdminUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    target = await session.get(AppUser, user_id)
    if target is None:
        raise NotFound("用户不存在", code="user_not_found")

    try:
        points = int(payload.get("points") or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError("points 必须是整数", detail={"field": "points"}) from exc

    if points == 0:
        raise ValidationError("充值点数不能为 0", detail={"field": "points"})
    if abs(points) > 10_000_000:
        raise ValidationError("单次调整不能超过 1000 万点", detail={"field": "points"})

    account = await billing_service.recharge(
        session,
        user_id,
        points,
        operator_id=admin.id,
        note=str(payload.get("note") or "") or ("管理员充值" if points > 0 else "管理员扣减"),
        idempotency_key=payload.get("idempotency_key"),
    )
    await session.commit()
    return {
        "user_id": user_id,
        "available": account.available,
        "frozen": account.frozen,
        "delta": points,
    }


@router.get("/admin/prices")
async def admin_prices(
    admin: AdminUser, session: SessionDep, kind: str | None = None
) -> dict[str, Any]:
    rows = await pricing_service.list_prices(session, kind=kind)
    return {"total": len(rows), "items": [pricing_service.price_out(r) for r in rows]}


@router.put("/admin/prices/{code}")
async def admin_set_price(
    code: str,
    admin: AdminUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    try:
        points = int(payload.get("points"))
    except (TypeError, ValueError) as exc:
        raise ValidationError("points 必须是整数", detail={"field": "points"}) from exc
    rule = await pricing_service.set_price(
        session, code, points, enabled=payload.get("enabled")
    )
    return pricing_service.price_out(rule)


@router.post("/admin/prices/seed")
async def admin_seed_prices(admin: AdminUser, session: SessionDep) -> dict[str, Any]:
    added = await pricing_service.seed_defaults(session)
    return {"added": added}
