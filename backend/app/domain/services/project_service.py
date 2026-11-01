"""项目服务层：REST 与 MCP 共用，不存在两套业务逻辑。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models.project import Project
from app.errors import NotFound


async def list_projects(
    session: AsyncSession, owner_id: str, *, limit: int = 50, offset: int = 0
) -> tuple[list[Project], int]:
    base = select(Project).where(Project.owner_id == owner_id)
    total = await session.scalar(
        select(func.count()).select_from(base.subquery())
    )
    rows = await session.scalars(
        base.order_by(Project.created_at.desc()).limit(limit).offset(offset)
    )
    return list(rows), int(total or 0)


async def get_project(session: AsyncSession, owner_id: str, project_id: str) -> Project:
    project = await session.scalar(
        select(Project).where(Project.id == project_id, Project.owner_id == owner_id)
    )
    if project is None:
        raise NotFound("项目不存在", code="project_not_found")
    return project


async def create_project(
    session: AsyncSession,
    owner_id: str,
    *,
    name: str,
    description: str = "",
    target_duration_s: int = 0,
    episode_count: int = 0,
    locks_prefill: dict[str, Any] | None = None,
) -> Project:
    """建项目。

    `locks_prefill` 只放用户在新建流程里**亲手选过**的项（目前是画幅）。
    刻意不写 status=locked —— 七道锁没锁完就是 draft，预填只是省得用户回头再点一次。
    `episode_count` 是排产信息（计划拍几集），0 = 未设定，不参与锁判定。
    """
    project = Project(
        owner_id=owner_id,
        name=name.strip(),
        description=description.strip(),
        status="draft",
        target_duration_s=target_duration_s,
        episode_count=max(0, episode_count),
        locks_json={k: v for k, v in (locks_prefill or {}).items() if v} or None,
    )
    session.add(project)
    await session.commit()
    await session.refresh(project)

    # 自动绑定所有已启用的技能（用户不需要手动绑定）
    from sqlalchemy import select
    from app.domain.models.skill import Skill, ProjectSkill
    enabled_skills = (
        await session.scalars(select(Skill).where(Skill.enabled.is_(True)))
    ).all()
    for sk in enabled_skills:
        link = ProjectSkill(
            project_id=project.id,
            skill_id=sk.id,
            priority=50,
            bound_by=owner_id,
        )
        session.add(link)
    await session.commit()

    return project


async def update_project(
    session: AsyncSession,
    owner_id: str,
    project_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    story_summary: str | None = None,
) -> Project:
    """改项目基本信息。目前只开放名字与选题（选题是剧本的源头）。"""
    project = await get_project(session, owner_id, project_id)
    if name is not None:
        project.name = name.strip()[:128]
    if description is not None:
        # 改了选题而没有同时提交新总纲时，旧总纲已经失效，避免继续误导正文生成。
        if description.strip() != project.description and story_summary is None:
            project.story_summary = ""
        project.description = description.strip()
    if story_summary is not None:
        project.story_summary = story_summary.strip()
    await session.commit()
    await session.refresh(project)
    return project
