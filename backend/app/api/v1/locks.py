"""七道前置锁路由。"""

from __future__ import annotations

from fastapi import APIRouter

from app.deps import CurrentUser, SessionDep
from app.domain import locks as lock_defs
from app.domain.schemas.lock import LocksIn, LockStateOut, RuleCoreOut
from app.domain.services import lock_service

router = APIRouter(tags=["locks"])


@router.get("/rule-core", response_model=RuleCoreOut)
async def get_rule_core(user: CurrentUser) -> RuleCoreOut:
    """平台级规则内核：七道前置锁定义 + 单段上限 + 模型标签。

    不绑定项目，供全局「规则内核」页展示，让规则定义从单个项目概览里独立出来。
    """
    return RuleCoreOut(
        definitions=lock_defs.definitions(),
        segment_max_seconds=lock_defs.SEGMENT_MAX_SECONDS,
        model_labels=lock_defs.MODEL_LABELS,
    )


@router.get("/projects/{project_id}/locks", response_model=LockStateOut)
async def get_locks(
    project_id: str, user: CurrentUser, session: SessionDep
) -> LockStateOut:
    state = await lock_service.get_state(session, user.id, project_id)
    return LockStateOut(**state)


@router.put("/projects/{project_id}/locks", response_model=LockStateOut)
async def set_locks(
    project_id: str, payload: LocksIn, user: CurrentUser, session: SessionDep
) -> LockStateOut:
    state = await lock_service.set_locks(
        session,
        user.id,
        project_id,
        payload.locks,
        target_duration_s=payload.target_duration_s,
    )
    return LockStateOut(**state)
