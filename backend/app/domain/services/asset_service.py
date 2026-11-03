"""资产服务：上传、查询、绑定、删除、签名访问。

上传统一走 `ObjectStore` 的原子写；文件类型靠 MIME + 后缀双判。
生成物则从任务落盘后的 `StoredFile` 直接登记，不重复探测。
"""

from __future__ import annotations

from typing import Any, BinaryIO

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import utcnow
from app.domain.models.asset import Asset
from app.domain.models.user import AppUser
from app.domain.services import project_service
from app.errors import Forbidden, NotFound, ValidationError
from app.logging import get_logger
from app.storage import object_store
from app.utils.ids import new_id

log = get_logger(__name__)

MAX_UPLOAD_BYTES = 512 * 1024 * 1024  # 单文件 512 MiB

ALLOWED_KINDS = {
    "image/png": "image",
    "image/jpeg": "image",
    "image/webp": "image",
    "image/gif": "image",
    "video/mp4": "video",
    "video/quicktime": "video",
    "video/webm": "video",
    "audio/mpeg": "audio",
    "audio/wav": "audio",
    "audio/mp4": "audio",
    "text/plain": "text",
}

ROLES = {
    "character",
    "scene",
    "prop",
    "keyframe",
    "segment_video",
    "voice_audition",
    "bgm",
    # 角色音色样本：target_kind=character_voice，target_id=稳定角色 subject id
    "voice",
    # 按生成段和人物音色合成的准确对白参考音轨
    "dialogue",
    # 段缝尾帧截帧（尾帧锚定法）—— 上一段真实末帧，作下一段的画面依据
    "seam",
    "other",
}

SUBJECT_REVIEW_PENDING = "pending"
SUBJECT_REVIEW_CONFIRMED = "confirmed"
SUBJECT_REVIEW_SUPERSEDED = "superseded"


def subject_review_status(asset: Asset) -> str | None:
    """设定图的人工确认状态。

    旧版已生成设定图没有 review_status，按「待确认」处理，
    避免历史误图继续被画布、分镜或 H3 当成正式参考。
    """
    if (
        asset.kind != "image"
        or asset.target_kind != "subject"
        or asset.source != "generated"
    ):
        return None
    value = str((asset.meta_json or {}).get("review_status") or "").strip().lower()
    if value in {
        SUBJECT_REVIEW_PENDING,
        SUBJECT_REVIEW_CONFIRMED,
        SUBJECT_REVIEW_SUPERSEDED,
    }:
        return value
    return SUBJECT_REVIEW_PENDING


def is_confirmed_subject_asset(asset: Asset) -> bool:
    """非设定素材不受此门限；设定图只有人工确认后才可投入生产。"""
    status = subject_review_status(asset)
    return status is None or status == SUBJECT_REVIEW_CONFIRMED


def kind_of(mime: str, filename: str = "") -> str:
    mime = (mime or "").split(";")[0].strip().lower()
    if mime in ALLOWED_KINDS:
        return ALLOWED_KINDS[mime]
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return {
        "png": "image",
        "jpg": "image",
        "jpeg": "image",
        "webp": "image",
        "gif": "image",
        "mp4": "video",
        "mov": "video",
        "webm": "video",
        "mp3": "audio",
        "wav": "audio",
        "m4a": "audio",
    }.get(ext, "other")


async def upload_asset(
    session: AsyncSession,
    owner: AppUser,
    project_id: str,
    *,
    filename: str,
    mime: str,
    stream: BinaryIO,
    role: str = "other",
    name: str = "",
    anchor_code: str | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
) -> Asset:
    await project_service.get_project(session, owner.id, project_id)

    if role not in ROLES:
        raise ValidationError(
            f"未知的资产角色：{role}",
            detail={"field": "role", "valid": sorted(ROLES)},
        )

    mime = (mime or "").split(";")[0].strip().lower()
    kind = kind_of(mime, filename)
    if kind == "other":
        raise ValidationError(
            "不支持的文件类型",
            detail={"field": "file", "mime": mime, "filename": filename},
            hint="支持 png/jpg/webp/gif、mp4/mov/webm、mp3/wav/m4a、txt",
        )

    asset_id = new_id()
    stored = await object_store.aput_stream(
        project_id,
        asset_id,
        stream,
        mime=mime or object_store.guess_mime(filename.rsplit(".", 1)[-1] if "." in filename else ""),
        limit_bytes=MAX_UPLOAD_BYTES,
    )

    asset = Asset(
        id=asset_id,
        project_id=project_id,
        owner_id=owner.id,
        kind=kind,
        source="upload",
        role=role,
        name=(name or filename)[:255],
        mime=stored.mime,
        ext=stored.ext,
        bytes=stored.bytes,
        width=stored.width,
        height=stored.height,
        sha256=stored.sha256,
        rel_path=stored.rel_path,
        thumb_rel_path=stored.thumb_rel_path,
        anchor_code=anchor_code,
        target_kind=target_kind,
        target_id=target_id,
        meta_json={"original_name": filename},
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    log.info("资产已上传 id=%s kind=%s bytes=%s", asset.id, asset.kind, asset.bytes)
    return asset


async def register_generated(
    session: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    asset_id: str,
    stored: object_store.StoredFile,
    task_id: str,
    kind: str,
    role: str,
    name: str,
    target_kind: str | None,
    target_id: str | None,
    remote_url: str | None,
    remote_expires_at=None,  # noqa: ANN001
    meta: dict[str, Any] | None = None,
) -> Asset:
    """生成物落盘后登记。调用方负责 commit。"""
    asset_meta = dict(meta or {})
    if kind == "image" and target_kind == "subject":
        asset_meta["review_status"] = SUBJECT_REVIEW_PENDING
    asset = Asset(
        id=asset_id,
        project_id=project_id,
        owner_id=owner_id,
        kind=kind,
        source="generated",
        role=role,
        name=name[:255],
        mime=stored.mime,
        ext=stored.ext,
        bytes=stored.bytes,
        width=stored.width,
        height=stored.height,
        sha256=stored.sha256,
        rel_path=stored.rel_path,
        thumb_rel_path=stored.thumb_rel_path,
        target_kind=target_kind,
        target_id=target_id,
        task_id=task_id,
        remote_url=remote_url[:1024] if remote_url else None,
        remote_expires_at=remote_expires_at,
        meta_json=asset_meta,
    )
    session.add(asset)
    return asset


async def get_asset(session: AsyncSession, asset_id: str) -> Asset:
    asset = await session.get(Asset, asset_id)
    if asset is None or asset.status == "deleted":
        raise NotFound("资产不存在", code="asset_not_found")
    return asset


async def get_owned_asset(session: AsyncSession, owner: AppUser, asset_id: str) -> Asset:
    asset = await get_asset(session, asset_id)
    if asset.owner_id != owner.id and owner.role != "admin":
        raise Forbidden("无权访问该资产", code="asset_forbidden")
    return asset


async def list_assets(
    session: AsyncSession,
    project_id: str,
    *,
    kind: str | None = None,
    role: str | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
    anchor_code: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[Asset], int]:
    stmt = select(Asset).where(Asset.project_id == project_id, Asset.status == "ready")
    if kind:
        stmt = stmt.where(Asset.kind == kind)
    if role:
        stmt = stmt.where(Asset.role == role)
    if target_kind:
        stmt = stmt.where(Asset.target_kind == target_kind)
    if target_id:
        stmt = stmt.where(Asset.target_id == target_id)
    if anchor_code:
        stmt = stmt.where(Asset.anchor_code == anchor_code)

    total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await session.scalars(
        stmt.order_by(Asset.created_at.desc()).limit(min(limit, 300)).offset(offset)
    )
    return list(rows), int(total)


async def delete_asset(session: AsyncSession, owner: AppUser, asset_id: str) -> None:
    asset = await get_owned_asset(session, owner, asset_id)
    asset.status = "deleted"
    await session.commit()
    # 文件先留着，由清理任务统一回收（避免删库成功删文件失败导致数据不一致）
    log.info("资产已标记删除 id=%s", asset.id)


async def bind_target(
    session: AsyncSession,
    owner: AppUser,
    asset_id: str,
    *,
    target_kind: str,
    target_id: str,
    role: str | None = None,
    anchor_code: str | None = None,
) -> Asset:
    asset = await get_owned_asset(session, owner, asset_id)
    asset.target_kind = target_kind
    asset.target_id = target_id
    if role:
        asset.role = role
    if target_kind == "subject" and target_id:
        from app.domain.services import script_service

        anchors = await script_service.subject_anchors(session, asset.project_id)
        canonical = script_service.subject_target_anchor_map(anchors).get(target_id)
        asset.anchor_code = canonical or anchor_code or asset.anchor_code
    elif anchor_code is not None:
        asset.anchor_code = anchor_code
    await session.commit()
    await session.refresh(asset)
    return asset


async def confirm_subject_asset(
    session: AsyncSession,
    owner: AppUser,
    asset_id: str,
) -> Asset:
    """确认一张设定图为该人物/场景/道具当前正式参考。

    同一 target 只保留一张 confirmed；旧版降为 superseded，
    仍保留在资产库中供回看。
    """
    asset = await get_owned_asset(session, owner, asset_id)
    if (
        asset.kind != "image"
        or asset.source != "generated"
        or asset.target_kind != "subject"
        or not asset.target_id
    ):
        raise ValidationError(
            "只有人物、场景和道具设定图需要确认",
            code="subject_confirmation_not_applicable",
        )

    others = list(
        await session.scalars(
            select(Asset).where(
                Asset.project_id == asset.project_id,
                Asset.kind == "image",
                Asset.target_kind == "subject",
                Asset.target_id == asset.target_id,
                Asset.status == "ready",
                Asset.id != asset.id,
            )
        )
    )
    for previous in others:
        if subject_review_status(previous) == SUBJECT_REVIEW_CONFIRMED:
            previous.meta_json = {
                **(previous.meta_json or {}),
                "review_status": SUBJECT_REVIEW_SUPERSEDED,
                "superseded_at": utcnow().isoformat(),
                "superseded_by": asset.id,
            }

    # The stable subject target id is authoritative. Repair old name-based anchors
    # while confirming so later storyboard/H3 calls use the same canonical code.
    from app.domain.services import script_service

    anchors = await script_service.subject_anchors(session, asset.project_id)
    canonical = script_service.subject_target_anchor_map(anchors).get(asset.target_id)
    if canonical:
        asset.anchor_code = canonical

    asset.meta_json = {
        **(asset.meta_json or {}),
        "review_status": SUBJECT_REVIEW_CONFIRMED,
        "confirmed_at": utcnow().isoformat(),
        "confirmed_by": owner.id,
    }
    await session.commit()
    await session.refresh(asset)
    return asset


async def storage_state(session: AsyncSession, project_id: str) -> dict[str, Any]:
    total_bytes = await session.scalar(
        select(func.coalesce(func.sum(Asset.bytes), 0)).where(
            Asset.project_id == project_id, Asset.status == "ready"
        )
    )
    count = await session.scalar(
        select(func.count()).select_from(Asset).where(
            Asset.project_id == project_id, Asset.status == "ready"
        )
    )
    quota = await object_store.aquota_state()
    return {
        "project_bytes": int(total_bytes or 0),
        "project_assets": int(count or 0),
        **quota,
        "disk_free_bytes": object_store.disk_free_bytes(),
    }


# ---------------- 序列化 ----------------


def signed_urls(asset: Asset) -> tuple[str | None, str | None]:
    """生成带签名的访问地址。前端 <img> 不能带 Authorization 头，靠签名放行。"""
    if asset.status != "ready" or not asset.rel_path:
        return None, None
    exp, sig = object_store.sign_path(asset.rel_path)
    raw = f"/api/v1/assets/{asset.id}/raw?exp={exp}&sig={sig}"

    thumb = None
    if asset.thumb_rel_path:
        texp, tsig = object_store.sign_path(asset.thumb_rel_path)
        thumb = f"/api/v1/assets/{asset.id}/thumb?exp={texp}&sig={tsig}"
    return raw, thumb


def asset_out(asset: Asset, *, with_urls: bool = True) -> dict[str, Any]:
    raw, thumb = signed_urls(asset) if with_urls else (None, None)
    return {
        "id": asset.id,
        "project_id": asset.project_id,
        "kind": asset.kind,
        "source": asset.source,
        "role": asset.role,
        "name": asset.name,
        "mime": asset.mime,
        "ext": asset.ext,
        "bytes": asset.bytes,
        "width": asset.width,
        "height": asset.height,
        "duration_ms": asset.duration_ms,
        "anchor_code": asset.anchor_code,
        "target_kind": asset.target_kind,
        "target_id": asset.target_id,
        "task_id": asset.task_id,
        "url": raw,
        "thumb_url": thumb,
        "meta": asset.meta_json or {},
        "review_status": subject_review_status(asset),
        "created_at": asset.created_at.isoformat(),
    }


def storage_config() -> dict[str, Any]:
    return {
        "root": str(settings.storage_root),
        "quota_gb": settings.storage_quota_gb,
    }
