"""认证服务：注册、登录、刷新令牌轮换、PAT 签发。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import utcnow
from app.domain.models.point import PointAccount
from app.domain.models.user import AppUser, RefreshToken, UserPat
from app.domain.schemas.auth import TokenOut, UserOut
from app.errors import Conflict, Unauthorized, ValidationError
from app.utils.security import (
    create_access_token,
    hash_password,
    hash_token,
    new_opaque_token,
    new_pat,
    verify_password,
)


async def register(
    session: AsyncSession, *, email: str, password: str, display_name: str = ""
) -> AppUser:
    email = email.strip().lower()
    exists = await session.scalar(select(AppUser.id).where(AppUser.email == email))
    if exists:
        raise Conflict("该邮箱已注册", code="email_taken", hint="换一个邮箱或直接登录")

    user = AppUser(
        email=email,
        password_hash=hash_password(password),
        display_name=display_name or email.split("@")[0],
        role="creator",
    )
    session.add(user)
    await session.flush()

    session.add(PointAccount(user_id=user.id, available=0, frozen=0))
    await session.commit()
    await session.refresh(user)
    return user


async def authenticate(session: AsyncSession, *, email: str, password: str) -> AppUser:
    email = email.strip().lower()
    user = await session.scalar(select(AppUser).where(AppUser.email == email))
    if user is None or not verify_password(password, user.password_hash):
        # 不区分"用户不存在"与"密码错误"，避免账号枚举
        raise Unauthorized("邮箱或密码不正确", code="bad_credentials")
    if not user.is_active:
        raise Unauthorized("账号已被停用", code="user_disabled")
    user.last_login_at = utcnow()
    await session.commit()
    return user


async def issue_tokens(
    session: AsyncSession, user: AppUser, *, user_agent: str = ""
) -> TokenOut:
    access, expires_in = create_access_token(user.id, user.role)

    plain_refresh = new_opaque_token()
    session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(plain_refresh),
            expires_at=utcnow() + timedelta(days=settings.refresh_token_ttl_days),
            user_agent=user_agent[:255],
            created_at=utcnow(),
        )
    )
    await session.commit()

    return TokenOut(
        access_token=access,
        refresh_token=plain_refresh,
        expires_in=expires_in,
        user=UserOut.model_validate(user),
    )


async def rotate_refresh(
    session: AsyncSession, *, refresh_token: str, user_agent: str = ""
) -> TokenOut:
    token_hash = hash_token(refresh_token)
    row = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
    )
    if row is None:
        raise Unauthorized("刷新令牌无效", code="invalid_refresh")
    if row.revoked_at is not None:
        # 复用检测：已轮换的令牌被再次使用，视为泄露 —— 吊销该用户全部刷新令牌
        await _revoke_all(session, row.user_id)
        raise Unauthorized(
            "刷新令牌已失效，请重新登录", code="refresh_reused", hint="出于安全考虑已登出全部设备"
        )
    if row.expires_at <= utcnow():
        raise Unauthorized("刷新令牌已过期", code="refresh_expired")

    user = await session.get(AppUser, row.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("用户不可用", code="user_disabled")

    access, expires_in = create_access_token(user.id, user.role)
    plain_refresh = new_opaque_token()
    new_row = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(plain_refresh),
        expires_at=utcnow() + timedelta(days=settings.refresh_token_ttl_days),
        user_agent=user_agent[:255],
        created_at=utcnow(),
    )
    session.add(new_row)
    await session.flush()

    row.revoked_at = utcnow()
    row.replaced_by = new_row.id
    await session.commit()

    return TokenOut(
        access_token=access,
        refresh_token=plain_refresh,
        expires_in=expires_in,
        user=UserOut.model_validate(user),
    )


async def revoke_refresh(session: AsyncSession, *, refresh_token: str) -> None:
    row = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(refresh_token))
    )
    if row and row.revoked_at is None:
        row.revoked_at = utcnow()
        await session.commit()


async def _revoke_all(session: AsyncSession, user_id: str) -> None:
    rows = await session.scalars(
        select(RefreshToken).where(
            RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
        )
    )
    now = utcnow()
    for row in rows:
        row.revoked_at = now
    await session.commit()


# ---------------- PAT ----------------


async def create_pat(
    session: AsyncSession,
    user: AppUser,
    *,
    name: str,
    scopes: list[str],
    expires_in_days: int | None = None,
) -> tuple[UserPat, str]:
    valid = {"read", "write", "generate"}
    bad = set(scopes) - valid
    if bad:
        raise ValidationError(
            f"未知的权限范围：{', '.join(sorted(bad))}",
            detail={"valid_scopes": sorted(valid)},
            hint="scope 只能是 read / write / generate",
        )

    plain, token_hash, prefix = new_pat()
    pat = UserPat(
        user_id=user.id,
        name=name,
        token_hash=token_hash,
        prefix=prefix,
        scopes=scopes,
        expires_at=utcnow() + timedelta(days=expires_in_days) if expires_in_days else None,
    )
    session.add(pat)
    await session.commit()
    await session.refresh(pat)
    return pat, plain


async def list_pats(session: AsyncSession, user_id: str) -> list[UserPat]:
    rows = await session.scalars(
        select(UserPat)
        .where(UserPat.user_id == user_id, UserPat.revoked_at.is_(None))
        .order_by(UserPat.created_at.desc())
    )
    return list(rows)


async def revoke_pat(session: AsyncSession, user_id: str, pat_id: str) -> None:
    pat = await session.scalar(
        select(UserPat).where(UserPat.id == pat_id, UserPat.user_id == user_id)
    )
    if pat and pat.revoked_at is None:
        pat.revoked_at = utcnow()
        await session.commit()


async def resolve_pat(session: AsyncSession, plain: str) -> UserPat:
    """PAT 认证：供 MCP / CLI 使用，完全继承该用户权限与积分。"""
    pat = await session.scalar(
        select(UserPat).where(UserPat.token_hash == hash_token(plain))
    )
    if pat is None:
        raise Unauthorized("访问令牌无效", code="invalid_pat")
    if pat.revoked_at is not None:
        raise Unauthorized("访问令牌已被吊销", code="pat_revoked")
    if pat.expires_at and pat.expires_at <= utcnow():
        raise Unauthorized("访问令牌已过期", code="pat_expired")
    pat.last_used_at = utcnow()
    await session.commit()
    return pat
