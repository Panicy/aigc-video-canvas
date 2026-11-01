"""供应商配置服务：库优先、.env 兜底。

界面上永远不回传明文 key，只回 `api_key_hint`（尾 4 位）+ `source`（db/env）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domain.models.provider import ProviderConfig
from app.errors import NotFound, ValidationError
from app.logging import get_logger
from app.utils import crypto

log = get_logger(__name__)

# 单一事实来源：新增供应商只改这里
PROVIDER_SPECS: dict[str, dict[str, Any]] = {
    "xibapi": {
        "label": "小扳手 xibapi",
        "kind": "image",
        "env_key": "xibapi_api_key",
        "env_base": "xibapi_base_url",
        "default_base": "https://xibapi.com",
        "note": "gpt-image 系列出图，图片 URL 仅 5 小时有效",
    },
    "compshare": {
        "label": "CompShare · MiniMax H3",
        "kind": "video",
        "env_key": "comp_share_api_key",
        "env_base": "comp_share_base_url",
        "default_base": "https://cp.compshare.cn",
        "note": "H3 视频生成，异步任务 + 平台侧积分预占",
    },
    "mock": {
        "label": "Mock 占位（链路自测）",
        "kind": "image",
        "env_key": None,
        "env_base": None,
        "default_base": "",
        "note": "不调外部接口，出占位图，用于验证队列与计费",
    },
    "deepseek": {
        "label": "DeepSeek（Agent 大脑）",
        "kind": "llm",
        "env_key": "llm_api_key",
        "env_base": "llm_base_url",
        "default_base": "https://api.deepseek.com",
        "note": "OpenAI 兼容协议。填任意兼容中转（含 base_url）也能用，如 Ollama、vLLM、月之暗面",
    },
    "xunfei": {
        "label": "讯飞 MaaS · spark-x2.6（Agent 大脑）",
        "kind": "llm",
        "env_key": None,
        "env_base": None,
        "default_base": "https://maas-api.cn-huabei-1.xf-yun.com/v2",
        "note": "OpenAI 兼容协议，华北节点。模型名 spark-x2.6（推理模型，思考在 reasoning_content）。base_url 须含 /v2 版本目录",
    },
}


def _env_key(provider: str) -> str:
    spec = PROVIDER_SPECS.get(provider) or {}
    field = spec.get("env_key")
    return str(getattr(settings, field, "") or "") if field else ""


def _env_base(provider: str) -> str:
    spec = PROVIDER_SPECS.get(provider) or {}
    field = spec.get("env_base")
    if field:
        return str(getattr(settings, field, "") or "")
    return str(spec.get("default_base") or "")


async def _row(session: AsyncSession, provider: str) -> ProviderConfig | None:
    return await session.scalar(
        select(ProviderConfig).where(ProviderConfig.provider == provider)
    )


async def seed_providers(session: AsyncSession) -> int:
    """保证每家有一行；.env 里已有的 key 迁进库，界面上就能看到"已配置"。"""
    added = 0
    for name, spec in PROVIDER_SPECS.items():
        row = await _row(session, name)
        if row is not None:
            continue
        env_key = _env_key(name)
        row = ProviderConfig(
            provider=name,
            label=str(spec["label"]),
            kind=str(spec["kind"]),
            base_url=_env_base(name) or str(spec["default_base"]),
            api_key_enc=crypto.encrypt(env_key) if env_key else "",
            api_key_hint=crypto.mask(env_key),
            enabled=True,
            note=str(spec.get("note") or ""),
        )
        session.add(row)
        added += 1
    if added:
        await session.commit()
        log.info("供应商配置初始化 %s 条（已迁移 .env 中的 key）", added)
    return added


async def seed_on_startup() -> None:
    from app.db.session import session_scope

    try:
        async with session_scope() as session:
            await seed_providers(session)
    except Exception as exc:  # noqa: BLE001 - 不该阻断启动
        log.warning("供应商配置 seed 失败：%s", exc)


async def get_api_key(session: AsyncSession, provider: str) -> str:
    """明文 key。库里优先，其次 .env。"""
    row = await _row(session, provider)
    if row is not None and row.api_key_enc:
        try:
            return crypto.decrypt(row.api_key_enc)
        except Exception as exc:  # noqa: BLE001
            log.warning("供应商 %s 的密钥解密失败，回落 .env：%s", provider, exc)
    return _env_key(provider)


async def get_base_url(session: AsyncSession, provider: str) -> str:
    row = await _row(session, provider)
    if row is not None and row.base_url:
        return row.base_url
    return _env_base(provider)


async def is_configured(session: AsyncSession, provider: str) -> bool:
    if provider == "mock":
        return True
    return bool(await get_api_key(session, provider))


async def set_config(
    session: AsyncSession,
    provider: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    enabled: bool | None = None,
    operator_id: str | None = None,
) -> ProviderConfig:
    spec = PROVIDER_SPECS.get(provider)
    if spec is None:
        raise NotFound(
            f"未知的供应商：{provider}",
            code="provider_not_found",
            detail={"valid": list(PROVIDER_SPECS)},
        )

    row = await _row(session, provider)
    if row is None:
        row = ProviderConfig(
            provider=provider,
            label=str(spec["label"]),
            kind=str(spec["kind"]),
            base_url=str(spec["default_base"]),
        )
        session.add(row)

    if api_key is not None:
        key = api_key.strip()
        if key and len(key) < 8:
            raise ValidationError(
                "Key 太短，看起来不像有效密钥",
                detail={"field": "api_key", "min_length": 8},
            )
        row.api_key_enc = crypto.encrypt(key) if key else ""
        row.api_key_hint = crypto.mask(key)
        log.info("供应商 %s 的密钥已更新（尾号 %s）", provider, row.api_key_hint[-4:] or "空")

    if base_url is not None:
        row.base_url = base_url.strip().rstrip("/")
    if enabled is not None:
        row.enabled = enabled
    row.updated_by = operator_id

    await session.commit()
    await session.refresh(row)
    return row


async def list_providers(session: AsyncSession) -> list[dict[str, Any]]:
    rows = {r.provider: r for r in await session.scalars(select(ProviderConfig))}
    out: list[dict[str, Any]] = []
    for name, spec in PROVIDER_SPECS.items():
        row = rows.get(name)
        db_key = bool(row and row.api_key_enc)
        env_key = bool(_env_key(name))
        configured = name == "mock" or db_key or env_key
        out.append(
            {
                "provider": name,
                "label": row.label if row else str(spec["label"]),
                "kind": row.kind if row else str(spec["kind"]),
                "base_url": (row.base_url if row and row.base_url else _env_base(name))
                or str(spec["default_base"]),
                "enabled": row.enabled if row else True,
                "configured": configured,
                "key_hint": row.api_key_hint if row else crypto.mask(_env_key(name)),
                "source": "db" if db_key else ("env" if env_key else "none"),
                "note": row.note if row else str(spec.get("note") or ""),
                "updated_at": row.updated_at.isoformat() if row else None,
            }
        )
    return out


def provider_out(row: ProviderConfig) -> dict[str, Any]:
    return {
        "provider": row.provider,
        "label": row.label,
        "kind": row.kind,
        "base_url": row.base_url,
        "enabled": row.enabled,
        "configured": row.provider == "mock" or bool(row.api_key_enc),
        "key_hint": row.api_key_hint,
        "source": "db" if row.api_key_enc else "none",
        "note": row.note,
        "updated_at": row.updated_at.isoformat(),
    }
