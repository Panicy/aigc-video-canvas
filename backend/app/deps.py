"""FastAPI 依赖：当前用户、权限。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.domain.models.user import AppUser
from app.errors import Forbidden, Unauthorized
from app.logging import user_id_var
from app.utils.security import decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_user(
    request: Request,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> AppUser:
    if credentials is None or not credentials.credentials:
        raise Unauthorized("未提供访问令牌")

    payload = decode_access_token(credentials.credentials)
    user_id = payload.get("sub")
    if not user_id:
        raise Unauthorized("令牌缺少用户标识", code="invalid_token")

    user = await session.scalar(select(AppUser).where(AppUser.id == user_id))
    if user is None:
        raise Unauthorized("用户不存在", code="user_not_found")
    if not user.is_active:
        raise Forbidden("账号已被停用", code="user_disabled")

    user_id_var.set(user.id)
    request.state.user_id = user.id
    return user


CurrentUser = Annotated[AppUser, Depends(get_current_user)]


async def require_admin(user: CurrentUser) -> AppUser:
    if user.role != "admin":
        raise Forbidden("需要管理员权限", code="admin_required")
    return user


AdminUser = Annotated[AppUser, Depends(require_admin)]
