"""生成路由：图片提交、任务查询、取消、模型目录。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Query

from app.deps import CurrentUser, SessionDep
from app.domain import catalog
from app.domain.models.asset import Asset
from app.domain.services import asset_service, generation_service, provider_service

router = APIRouter(tags=["generation"])


@router.get("/models")
async def list_models(session: SessionDep) -> dict[str, Any]:
    """模型目录 + 各供应商是否已配置（key 从库里读，改完即时生效）。"""
    providers = await provider_service.list_providers(session)
    return {
        "catalog": catalog.public_catalog(),
        "providers": providers,
    }


async def _asset_urls(session, task_ids: list[str]) -> dict[str, tuple[str | None, str | None]]:  # type: ignore[no-untyped-def]
    """批量取任务产出的签名地址，避免 N+1。"""
    from sqlalchemy import select

    if not task_ids:
        return {}
    rows = list(await session.scalars(select(Asset).where(Asset.task_id.in_(task_ids))))
    out: dict[str, tuple[str | None, str | None]] = {}
    for a in rows:
        if a.task_id:
            out[a.task_id] = asset_service.signed_urls(a)
    return out


@router.post("/projects/{project_id}/generations/image", status_code=201)
async def submit_image(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    task = await generation_service.submit_image(
        session,
        user,
        project_id,
        prompt=str(payload.get("prompt") or ""),
        model=payload.get("model"),
        aspect_ratio=payload.get("aspect_ratio"),
        size=payload.get("size"),
        image_size=payload.get("image_size"),
        reference_asset_ids=payload.get("reference_asset_ids") or [],
        target_kind=payload.get("target_kind"),
        target_id=payload.get("target_id"),
        provider_name=payload.get("provider"),
        created_via=str(payload.get("created_via") or "ui"),
        force=bool(payload.get("force")),
    )
    return generation_service.task_out(task)


@router.get("/generations")
async def list_tasks(
    user: CurrentUser,
    session: SessionDep,
    project_id: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
    limit: int = Query(30, ge=1, le=200),
) -> dict[str, Any]:
    tasks = await generation_service.list_tasks(
        session,
        user,
        project_id,
        status=status,
        kind=kind,
        target_kind=target_kind,
        target_id=target_id,
        limit=limit,
    )
    urls = await _asset_urls(session, [t.id for t in tasks if t.status == "succeeded"])
    items = []
    for t in tasks:
        raw, thumb = urls.get(t.id, (None, None))
        items.append(generation_service.task_out(t, asset_url=raw, thumb_url=thumb))
    return {"total": len(items), "items": items}


@router.get("/generations/{task_id}")
async def get_task(task_id: str, user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    task = await generation_service.get_owned_task(session, user, task_id)
    raw = thumb = None
    if task.asset_id:
        try:
            asset = await asset_service.get_asset(session, task.asset_id)
            raw, thumb = asset_service.signed_urls(asset)
        except Exception:  # noqa: BLE001
            pass
    return generation_service.task_out(task, asset_url=raw, thumb_url=thumb)


@router.post("/generations/{task_id}/cancel")
async def cancel_task(task_id: str, user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    task = await generation_service.cancel_task(session, user, task_id)
    return generation_service.task_out(task)


@router.get("/projects/{project_id}/generations/stats")
async def generation_stats(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    return await generation_service.stats(session, project_id)


@router.post("/projects/{project_id}/generations/video", status_code=201)
async def submit_video(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    """提交视频生成。按「单价/秒 × 时长」预占积分。"""
    task = await generation_service.submit_video(
        session,
        user,
        project_id,
        prompt=str(payload.get("prompt") or ""),
        model=payload.get("model"),
        resolution=str(payload.get("resolution") or "480P"),
        ratio=str(payload.get("ratio") or "9:16"),
        duration=int(payload.get("duration") or 5),
        segment_id=payload.get("segment_id"),
        target_kind=payload.get("target_kind"),
        target_id=payload.get("target_id"),
        first_frame_asset_id=payload.get("first_frame_asset_id"),
        last_frame_asset_id=payload.get("last_frame_asset_id"),
        reference_asset_ids=payload.get("reference_asset_ids") or [],
        reference_video_asset_ids=payload.get("reference_video_asset_ids") or [],
        reference_audio_asset_ids=payload.get("reference_audio_asset_ids") or [],
        mute_audio=bool(payload.get("mute_audio")),
        watermark=bool(payload.get("watermark")),
        provider_name=payload.get("provider"),
        created_via=str(payload.get("created_via") or "ui"),
        force=bool(payload.get("force")),
    )
    return generation_service.task_out(task)


@router.get("/projects/{project_id}/activity-log")
async def activity_log(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    """项目运行日志：历史记录、持久化事件与实时过程统一返回。"""
    from app.domain.services import activity_log as activity_log_service
    from app.domain.services import project_service

    await project_service.get_project(session, user.id, project_id)
    persisted = await activity_log_service.get_persisted(session, project_id, limit)
    history = await activity_log_service.get_domain_history(session, project_id, limit)
    live = activity_log_service.get_recent(limit=limit, project_id=project_id)
    items = activity_log_service.merge_recent(history, persisted, live, limit=limit)
    return {"items": items, "persistent": True}
