"""认证与 PAT 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.deps import CurrentUser, SessionDep
from app.domain.schemas.auth import (
    LoginIn,
    PatCreateIn,
    PatCreatedOut,
    PatOut,
    RefreshIn,
    RegisterIn,
    TokenOut,
    UserOut,
)
from app.domain.services import auth_service

router = APIRouter(tags=["auth"])


def _ua(request: Request) -> str:
    return request.headers.get("user-agent", "")


@router.post("/auth/register", response_model=TokenOut, status_code=201)
async def register(payload: RegisterIn, request: Request, session: SessionDep) -> TokenOut:
    user = await auth_service.register(
        session,
        email=payload.email,
        password=payload.password,
        display_name=payload.display_name,
    )
    return await auth_service.issue_tokens(session, user, user_agent=_ua(request))


@router.post("/auth/login", response_model=TokenOut)
async def login(payload: LoginIn, request: Request, session: SessionDep) -> TokenOut:
    user = await auth_service.authenticate(
        session, email=payload.email, password=payload.password
    )
    return await auth_service.issue_tokens(session, user, user_agent=_ua(request))


@router.post("/auth/refresh", response_model=TokenOut)
async def refresh(payload: RefreshIn, request: Request, session: SessionDep) -> TokenOut:
    return await auth_service.rotate_refresh(
        session, refresh_token=payload.refresh_token, user_agent=_ua(request)
    )


@router.post("/auth/logout", status_code=204)
async def logout(payload: RefreshIn, session: SessionDep) -> None:
    await auth_service.revoke_refresh(session, refresh_token=payload.refresh_token)


@router.get("/auth/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


# ---------------- PAT（供 WorkBuddy 连接器 / CLI） ----------------


@router.get("/admin/pats", response_model=list[PatOut])
async def list_pats(user: CurrentUser, session: SessionDep) -> list[PatOut]:
    rows = await auth_service.list_pats(session, user.id)
    return [PatOut.model_validate(r) for r in rows]


@router.post("/admin/pats", response_model=PatCreatedOut, status_code=201)
async def create_pat(
    payload: PatCreateIn, user: CurrentUser, session: SessionDep
) -> PatCreatedOut:
    pat, plain = await auth_service.create_pat(
        session,
        user,
        name=payload.name,
        scopes=payload.scopes,
        expires_in_days=payload.expires_in_days,
    )
    return PatCreatedOut(id=pat.id, name=pat.name, token=plain, scopes=pat.scopes)


@router.delete("/admin/pats/{pat_id}", status_code=204)
async def delete_pat(pat_id: str, user: CurrentUser, session: SessionDep) -> None:
    await auth_service.revoke_pat(session, user.id, pat_id)
