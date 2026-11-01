"""价目表读写。默认定价来自 catalog，首次启动时落库，之后以库为准。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import session_scope
from app.domain import catalog
from app.domain.models.pricing import PriceRule
from app.logging import get_logger

log = get_logger(__name__)


def _code(provider: str, model: str, tier: str) -> str:
    return f"{provider}:{model}:{tier}" if tier else f"{provider}:{model}"


async def seed_defaults(session: AsyncSession) -> int:
    """把 catalog 里的模型补进价格表。已存在的不覆盖 —— 管理员改过的价不能被重启冲掉。"""
    existing = set(await session.scalars(select(PriceRule.code)))
    added = 0

    for m in catalog.IMAGE_MODELS:
        code = _code(m["provider"], m["model"], m["tier"])
        if code in existing:
            continue
        session.add(
            PriceRule(
                code=code,
                provider=m["provider"],
                model=m["model"],
                kind="image",
                unit="image",
                tier=m["tier"],
                points=int(m["points"]),
                enabled=True,
                note=m["note"],
            )
        )
        added += 1

    # 视频按分辨率分档、按秒计价
    for m in catalog.VIDEO_MODELS:
        for resolution, pps in (m.get("points_per_second") or {}).items():
            code = _code(m["provider"], m["model"], resolution)
            if code in existing:
                continue
            session.add(
                PriceRule(
                    code=code,
                    provider=m["provider"],
                    model=m["model"],
                    kind="video",
                    unit="second",
                    tier=resolution,
                    points=int(pps),
                    enabled=True,
                    note=f"{m['label']} · 每秒",
                )
            )
            added += 1

    if added:
        await session.commit()
        log.info("价目表补入 %s 条默认价格", added)
    return added


async def seed_on_startup() -> None:
    try:
        async with session_scope() as session:
            await seed_defaults(session)
    except Exception as exc:  # noqa: BLE001 - seed 失败不该阻断启动
        log.warning("价目表 seed 失败：%s", exc)


async def list_prices(session: AsyncSession, kind: str | None = None) -> list[PriceRule]:
    stmt = select(PriceRule).order_by(PriceRule.provider, PriceRule.model)
    if kind:
        stmt = stmt.where(PriceRule.kind == kind)
    return list(await session.scalars(stmt))


async def set_price(
    session: AsyncSession, code: str, points: int, *, enabled: bool | None = None
) -> PriceRule:
    from app.errors import NotFound

    rule = await session.scalar(select(PriceRule).where(PriceRule.code == code))
    if rule is None:
        raise NotFound(f"价目不存在：{code}", code="price_not_found")
    rule.points = points
    if enabled is not None:
        rule.enabled = enabled
    await session.commit()
    await session.refresh(rule)
    return rule


def price_out(r: PriceRule) -> dict[str, Any]:
    return {
        "code": r.code,
        "provider": r.provider,
        "model": r.model,
        "kind": r.kind,
        "unit": r.unit,
        "tier": r.tier,
        "points": r.points,
        "enabled": r.enabled,
        "note": r.note,
    }
