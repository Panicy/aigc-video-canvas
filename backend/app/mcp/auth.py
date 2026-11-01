"""MCP 侧鉴权：PAT → 用户。完全继承该用户的积分与权限，无旁路。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select

from app.db.session import session_scope
from app.domain.models.point import PointAccount
from app.domain.models.user import AppUser
from app.domain.services import auth_service
from app.errors import AppError, Unauthorized

VALID_SCOPES = ("read", "write", "generate")


@dataclass(frozen=True)
class Principal:
    user_id: str
    email: str
    display_name: str
    role: str
    scopes: tuple[str, ...]
    available_points: int

    def has(self, scope: str) -> bool:
        return scope in self.scopes

    def require(self, scope: str) -> None:
        if not self.has(scope):
            raise Unauthorized(
                f"当前访问令牌缺少 `{scope}` 权限",
                code="scope_denied",
                hint=f"在平台「访问令牌」页面重新签发时勾上 {scope}",
            )


def _extract_token(ctx: Any) -> str:
    """streamableHttp 走 Authorization 头；stdio 回退到环境变量。"""
    headers = getattr(ctx, "headers", None) or {}
    auth = ""
    try:
        for key, value in dict(headers).items():
            if str(key).lower() == "authorization":
                auth = str(value)
                break
    except (TypeError, ValueError):
        auth = ""

    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token:
            return token

    env_token = os.environ.get("AIDRAMA_PAT", "").strip()
    if env_token:
        return env_token

    raise Unauthorized(
        "缺少访问令牌",
        code="missing_pat",
        hint="在 WorkBuddy 的 mcp.json 里为该连接器配置 headers.Authorization = Bearer <PAT>",
    )


async def principal_from_context(ctx: Any) -> Principal:
    token = _extract_token(ctx)
    async with session_scope() as session:
        pat = await auth_service.resolve_pat(session, token)
        user = await session.get(AppUser, pat.user_id)
        if user is None or not user.is_active:
            raise Unauthorized("用户不可用", code="user_disabled")
        account = await session.scalar(
            select(PointAccount).where(PointAccount.user_id == user.id)
        )
        return Principal(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=user.role,
            scopes=tuple(pat.scopes or ()),
            available_points=int(account.available) if account else 0,
        )


def to_error_payload(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, AppError):
        return exc.to_payload()
    return {"code": "internal_error", "message": str(exc)}
