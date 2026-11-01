"""锁服务：提交七锁 → 冻结项目。未锁完的项目不允许建集建段。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.domain import locks as lock_defs
from app.domain.models.project import Project
from app.domain.services import project_service
from app.errors import Conflict


async def get_state(
    session: AsyncSession, owner_id: str, project_id: str
) -> dict[str, Any]:
    project = await project_service.get_project(session, owner_id, project_id)
    summary = lock_defs.lock_summary(project.locks_json, project.target_duration_s)
    return {
        **summary,
        "project_id": project.id,
        "project_status": project.status,
        "lock_version": project.lock_version,
        "locks_locked_at": (
            project.locks_locked_at.isoformat() if project.locks_locked_at else None
        ),
        "definitions": lock_defs.definitions(),
    }


async def set_locks(
    session: AsyncSession,
    owner_id: str,
    project_id: str,
    locks: dict[str, Any],
    *,
    target_duration_s: int | None = None,
) -> dict[str, Any]:
    project = await project_service.get_project(session, owner_id, project_id)

    if target_duration_s is not None:
        project.target_duration_s = target_duration_s

    normalized = lock_defs.validate_locks(locks, project.target_duration_s)

    # 已锁定后再改 = 新版本；旧产物需重跑（P3 起生效）
    if project.status == "locked":
        project.lock_version += 1

    project.locks_json = normalized
    project.locks_locked_at = utcnow()
    project.status = "locked"
    await session.commit()
    await session.refresh(project)

    summary = lock_defs.lock_summary(normalized, project.target_duration_s)
    return {
        **summary,
        "project_id": project.id,
        "project_status": project.status,
        "lock_version": project.lock_version,
        "locks_locked_at": project.locks_locked_at.isoformat()
        if project.locks_locked_at
        else None,
        "definitions": lock_defs.definitions(),
    }


async def ensure_locked(session: AsyncSession, owner_id: str, project_id: str) -> Project:
    """建集/建段前调用：未锁完直接拒绝。"""
    project = await project_service.get_project(session, owner_id, project_id)
    summary = lock_defs.lock_summary(project.locks_json, project.target_duration_s)
    if project.status != "locked" or not summary["ready"]:
        raise Conflict(
            "项目七道前置锁未锁完，不能建集或切分镜",
            code="project_not_locked",
            detail={"missing": summary["missing"]},
            hint="先调用 PUT /projects/{id}/locks 提交七锁",
        )
    return project
