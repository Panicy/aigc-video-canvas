"""供应商密钥管理（仅管理员）。

Key 用 AES-GCM 加密落库，接口永不回传明文，只回尾号提示。
改完立刻生效 —— 下一个生成任务就会用新 key，不需要重启进程。
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Body

from app.deps import AdminUser, SessionDep
from app.domain.services import provider_service
from app.errors import ValidationError
from app.logging import get_logger

router = APIRouter(tags=["admin"])
log = get_logger(__name__)


@router.get("/admin/providers")
async def list_providers(admin: AdminUser, session: SessionDep) -> dict[str, Any]:
    items = await provider_service.list_providers(session)
    return {
        "total": len(items),
        "items": items,
        "note": "source=db 表示库里配了；env 表示回落到 .env；none 表示还没配",
    }


@router.put("/admin/providers/{provider}")
async def set_provider(
    provider: str,
    admin: AdminUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    """设置 Key / base_url / 启停。

    只传 `api_key` 会覆盖；传空字符串表示清空（回落到 .env）。
    """
    api_key = payload.get("api_key")
    if api_key is not None and not isinstance(api_key, str):
        raise ValidationError("api_key 必须是字符串", detail={"field": "api_key"})

    row = await provider_service.set_config(
        session,
        provider,
        api_key=api_key,
        base_url=payload.get("base_url"),
        enabled=payload.get("enabled"),
        operator_id=admin.id,
    )
    return provider_service.provider_out(row)


@router.post("/admin/providers/{provider}/test")
async def test_provider(
    provider: str, admin: AdminUser, session: SessionDep
) -> dict[str, Any]:
    """连通性探测：只验证 base_url 可达，不消耗额度。

    真正的鉴权错误要等第一次生成才会暴露，所以这里明确说明检查范围。
    """
    base_url = await provider_service.get_base_url(session, provider)
    has_key = await provider_service.is_configured(session, provider)

    if provider == "mock":
        return {"ok": True, "reachable": True, "has_key": True, "message": "Mock 不需要联网"}

    if not base_url:
        return {"ok": False, "reachable": False, "has_key": has_key, "message": "未配置 Base URL"}

    try:
        async with httpx.AsyncClient(
            timeout=8, trust_env=False, follow_redirects=True
        ) as client:
            resp = await client.get(base_url)
        return {
            "ok": True,
            "reachable": True,
            "http_status": resp.status_code,
            "has_key": has_key,
            "message": "地址可达" + ("，Key 已配置" if has_key else "，但还没配 Key"),
        }
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        return {
            "ok": False,
            "reachable": False,
            "has_key": has_key,
            "message": f"连不上：{exc}",
        }
