"""技能管理：安装、启停、项目绑定。

安装来源三种：白名单本地目录、zip 上传、远端 URL。
管理员才能装 —— 技能正文会直接进 Agent 的 system prompt，是不可忽视的注入面。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, File, UploadFile

from app.config import settings
from app.deps import AdminUser, CurrentUser, SessionDep
from app.domain.models.skill import Skill
from app.domain.services import project_service, skill_service
from app.errors import NotFound, ValidationError
from app.logging import get_logger

router = APIRouter(tags=["skill"])
log = get_logger(__name__)

MANIFEST_FILE_LIMIT = 400


def skill_out(skill: Any) -> dict[str, Any]:
    manifest = skill.manifest_json or {}
    stats = manifest.get("stats") or {}
    return {
        "id": skill.id,
        "name": skill.name,
        "version": skill.version,
        "display_name": skill.display_name,
        "description": skill.description,
        "source": skill.source,
        "source_ref": skill.source_ref,
        "enabled": skill.enabled,
        "size_bytes": skill.size_bytes,
        "file_count": skill.file_count,
        "stats": stats,
        "references": (manifest.get("references") or [])[:40],
        "scripts": (manifest.get("scripts") or [])[:20],
        "warnings": manifest.get("warnings") or [],
        "created_at": skill.created_at.isoformat(),
        "updated_at": skill.updated_at.isoformat(),
    }


@router.get("/skills")
async def list_skills(user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    rows = await skill_service.list_skills(session)
    return {"total": len(rows), "items": [skill_out(s) for s in rows]}


@router.get("/skills/importable")
async def list_importable(admin: AdminUser) -> dict[str, Any]:
    """列出白名单里能一键导入的技能。让"导入本地套装"成为一个按钮。"""
    roots = settings.skill_import_root_list
    items = skill_service.list_importable(roots) if roots else []
    return {
        "roots": [str(r) for r in roots],
        "total": len(items),
        "items": items,
        "note": (
            "白名单来自 backend/.env 的 SKILL_IMPORT_ROOTS"
            if roots
            else "未配置 SKILL_IMPORT_ROOTS，只能 zip 上传或 URL 安装"
        ),
    }


@router.post("/skills/install/local", status_code=201)
async def install_local(
    admin: AdminUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    path = str(payload.get("path") or "").strip()
    if not path:
        raise ValidationError("path 不能为空", hint="传技能目录的绝对路径")
    skill, created = await skill_service.install_local(
        session, Path(path), installed_by=admin.id
    )
    return {
        "created": created,
        "skill": skill_out(skill),
        "message": ("已安装" if created else "已更新") + f"：{skill.name} v{skill.version}",
    }


@router.post("/skills/install/zip", status_code=201)
async def install_zip(
    admin: AdminUser,
    session: SessionDep,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    data = await file.read()
    skill, created = await skill_service.install_zip(
        session, data, filename=file.filename or "upload.zip", installed_by=admin.id
    )
    return {
        "created": created,
        "skill": skill_out(skill),
        "message": ("已安装" if created else "已更新") + f"：{skill.name} v{skill.version}",
    }


@router.post("/skills/install/url", status_code=201)
async def install_url(
    admin: AdminUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    url = str(payload.get("url") or "").strip()
    if not url:
        raise ValidationError("url 不能为空")
    skill, created = await skill_service.install_url(session, url, installed_by=admin.id)
    return {
        "created": created,
        "skill": skill_out(skill),
        "message": ("已安装" if created else "已更新") + f"：{skill.name} v{skill.version}",
    }


@router.get("/skills/{skill_id}")
async def get_skill(skill_id: str, user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    skill = await session.get(Skill, skill_id)
    if skill is None:
        raise NotFound("技能不存在", detail={"skill_id": skill_id})
    data = skill_out(skill)
    files = (skill.manifest_json or {}).get("files") or []
    data["files"] = files[:MANIFEST_FILE_LIMIT]
    data["files_total"] = len(files)
    return data


@router.patch("/skills/{skill_id}")
async def patch_skill(
    skill_id: str, admin: AdminUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    enabled = payload.get("enabled")
    if enabled is None:
        raise ValidationError("只支持改 enabled 字段")
    skill = await skill_service.set_enabled(session, skill_id, bool(enabled))
    return skill_out(skill)


@router.delete("/skills/{skill_id}", status_code=204)
async def delete_skill(skill_id: str, admin: AdminUser, session: SessionDep) -> None:
    await skill_service.delete_skill(session, skill_id)


# ---------------- 项目绑定 ----------------


@router.get("/projects/{project_id}/skills")
async def list_project_skills(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    await project_service.get_project(session, user.id, project_id)
    items = await skill_service.list_bindings(session, project_id)
    return {
        "total": len(items),
        "items": items,
        "note": "绑定的技能会进入该项目 Agent 的上下文；未绑定的不加载",
    }


@router.post("/projects/{project_id}/skills", status_code=201)
async def bind_skill(
    project_id: str, user: CurrentUser, session: SessionDep, payload: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    await project_service.get_project(session, user.id, project_id)
    skill_id = str(payload.get("skill_id") or "").strip()
    if not skill_id:
        raise ValidationError("skill_id 不能为空")
    priority = int(payload.get("priority") or 100)
    await skill_service.bind(
        session, project_id, skill_id, bound_by=user.id, priority=priority
    )
    items = await skill_service.list_bindings(session, project_id)
    return {"total": len(items), "items": items}


@router.delete("/projects/{project_id}/skills/{skill_id}", status_code=204)
async def unbind_skill(
    project_id: str, skill_id: str, user: CurrentUser, session: SessionDep
) -> None:
    await project_service.get_project(session, user.id, project_id)
    await skill_service.unbind(session, project_id, skill_id)
