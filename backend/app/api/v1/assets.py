"""资产路由：上传、列表、签名访问、绑定、删除。

`/raw` 与 `/thumb` 走 HMAC 签名而不是 JWT —— 因为浏览器的 `<img src>` / `<video src>`
没法带 Authorization 头。签名里绑定了相对路径与过期时间，6 小时后自动失效。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, File, Form, Query, UploadFile
from fastapi.responses import FileResponse

from app.deps import CurrentUser, SessionDep
from app.domain.services import asset_service, voice_service
from app.errors import NotFound, ValidationError
from app.storage import object_store

router = APIRouter(tags=["assets"])


@router.post("/projects/{project_id}/voices/auditions", status_code=201)
async def generate_voice_audition(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    asset = await voice_service.generate_voice_audition(
        session,
        user,
        project_id,
        character_name=str(payload.get("character_name") or "").strip(),
        anchor_code=str(payload.get("anchor_code") or "").strip(),
        target_id=str(payload.get("target_id") or "").strip(),
        text=str(payload.get("text") or ""),
        gender=str(payload.get("gender") or "neutral"),
        voice_style=str(payload.get("voice_style") or ""),
    )
    return asset_service.asset_out(asset)


@router.post("/projects/{project_id}/voices/clone", status_code=201)
async def clone_character_voice(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
    name: str = Form(""),
    character_name: str = Form(...),
    anchor_code: str = Form(""),
    target_id: str = Form(...),
) -> dict[str, Any]:
    """Turn a clean audition WAV into a persistent IndexTTS character voice."""
    if (file.content_type or "").split(";")[0].strip().lower() not in {
        "audio/wav",
        "audio/x-wav",
        "audio/wave",
        "audio/vnd.wave",
    }:
        raise ValidationError(
            "创建人物音色前需要先转成 WAV",
            code="voice_wav_required",
        )
    audio = await file.read(15 * 1024 * 1024 + 1)
    if len(audio) > 15 * 1024 * 1024:
        raise ValidationError("音色样本不能超过 15 MiB", code="voice_file_too_large")
    asset = await voice_service.clone_character_voice(
        session,
        user,
        project_id,
        audio=audio,
        name=name,
        character_name=character_name,
        anchor_code=anchor_code,
        target_id=target_id,
    )
    return asset_service.asset_out(asset)


@router.post("/projects/{project_id}/assets/upload", status_code=201)
async def upload_asset(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
    role: str = Form("other"),
    name: str = Form(""),
    anchor_code: str = Form(""),
    target_kind: str = Form(""),
    target_id: str = Form(""),
) -> dict[str, Any]:
    asset = await asset_service.upload_asset(
        session,
        user,
        project_id,
        filename=file.filename or "upload.bin",
        mime=file.content_type or "",
        stream=file.file,
        role=role or "other",
        name=name,
        anchor_code=anchor_code or None,
        target_kind=target_kind or None,
        target_id=target_id or None,
    )
    return asset_service.asset_out(asset)


@router.get("/projects/{project_id}/assets")
async def list_assets(
    project_id: str,
    user: CurrentUser,
    session: SessionDep,
    kind: str | None = None,
    role: str | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
    anchor_code: str | None = None,
    limit: int = Query(100, ge=1, le=300),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    rows, total = await asset_service.list_assets(
        session,
        project_id,
        kind=kind,
        role=role,
        target_kind=target_kind,
        target_id=target_id,
        anchor_code=anchor_code,
        limit=limit,
        offset=offset,
    )
    return {
        "total": total,
        "items": [asset_service.asset_out(a) for a in rows],
    }


@router.get("/projects/{project_id}/storage")
async def project_storage(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    return await asset_service.storage_state(session, project_id)


@router.get("/assets/{asset_id}")
async def get_asset(asset_id: str, user: CurrentUser, session: SessionDep) -> dict[str, Any]:
    asset = await asset_service.get_owned_asset(session, user, asset_id)
    return asset_service.asset_out(asset)


@router.get("/assets/{asset_id}/raw")
async def asset_raw(
    asset_id: str,
    session: SessionDep,
    exp: int = Query(...),
    sig: str = Query(...),
) -> FileResponse:
    asset = await asset_service.get_asset(session, asset_id)
    object_store.verify_sign(asset.rel_path, exp, sig)

    path = object_store.abs_path(asset.rel_path)
    if not path.exists():
        raise NotFound("资产文件已不在磁盘上", code="asset_file_missing")

    return FileResponse(
        path,
        media_type=asset.mime or "application/octet-stream",
        filename=asset.name or path.name,
        headers={"Cache-Control": "private, max-age=1800"},
    )


@router.get("/assets/{asset_id}/thumb")
async def asset_thumb(
    asset_id: str,
    session: SessionDep,
    exp: int = Query(...),
    sig: str = Query(...),
) -> FileResponse:
    asset = await asset_service.get_asset(session, asset_id)
    rel = asset.thumb_rel_path or asset.rel_path
    object_store.verify_sign(rel, exp, sig)

    path = object_store.abs_path(rel)
    if not path.exists():
        raise NotFound("缩略图不存在", code="thumb_missing")

    return FileResponse(
        path,
        media_type="image/webp" if rel.endswith(".webp") else (asset.mime or "image/png"),
        headers={"Cache-Control": "private, max-age=1800"},
    )


@router.patch("/assets/{asset_id}/target")
async def bind_target(
    asset_id: str,
    user: CurrentUser,
    session: SessionDep,
    payload: dict[str, Any],
) -> dict[str, Any]:
    asset = await asset_service.bind_target(
        session,
        user,
        asset_id,
        target_kind=str(payload.get("target_kind") or ""),
        target_id=str(payload.get("target_id") or ""),
        role=payload.get("role"),
        anchor_code=payload.get("anchor_code"),
    )
    return asset_service.asset_out(asset)


@router.post("/assets/{asset_id}/confirm")
async def confirm_subject_asset(
    asset_id: str,
    user: CurrentUser,
    session: SessionDep,
) -> dict[str, Any]:
    """将人物/场景/道具设定图确认为正式生产参考。"""
    asset = await asset_service.confirm_subject_asset(session, user, asset_id)
    return asset_service.asset_out(asset)


@router.delete("/assets/{asset_id}", status_code=204)
async def delete_asset(asset_id: str, user: CurrentUser, session: SessionDep) -> None:
    await asset_service.delete_asset(session, user, asset_id)


@router.get("/projects/{project_id}/assets/coverage")
async def asset_coverage(
    project_id: str, user: CurrentUser, session: SessionDep
) -> dict[str, Any]:
    """素材接线单视角：按锚点分组统计，哪些槽位还是空的。"""
    rows, _ = await asset_service.list_assets(session, project_id, limit=300)
    buckets: dict[str, list[dict[str, Any]]] = {}
    pending = 0
    for a in rows:
        if asset_service.subject_review_status(a) == asset_service.SUBJECT_REVIEW_PENDING:
            pending += 1
        if not asset_service.is_confirmed_subject_asset(a):
            continue
        key = a.anchor_code or f"_{a.role}"
        buckets.setdefault(key, []).append(
            {"id": a.id, "name": a.name, "role": a.role, "width": a.width, "height": a.height}
        )
    return {
        "anchors": buckets,
        "total": len(rows),
        "confirmed_total": sum(len(items) for items in buckets.values()),
        "pending_confirmation": pending,
    }
