"""生成任务服务：提交、查询、取消。

三个设计点：
1. **幂等桶** —— 同一项目 + 同一目标 + 同样提示词，60 秒内重复提交返回同一个任务。
   Agent 重试不会重复烧钱。
2. **先算钱再建任务** —— 预占失败（余额不足）直接拒，不留下半截任务。
3. **参考图读字节** —— 供应商要 base64 data URL，本地资产先读出再内联，不依赖公网可达。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import utcnow
from app.domain import catalog
from app.domain.models.asset import Asset
from app.domain.models.generation import GenerationTask
from app.domain.models.storyboard import StoryboardSegment
from app.domain.models.user import AppUser
from app.domain.services import billing_service, project_service, provider_service
from app.errors import AppError, Conflict, Forbidden, NotFound, ValidationError
from app.logging import get_logger
from app.storage import object_store

log = get_logger(__name__)

IDEMPOTENCY_WINDOW_S = 60
MAX_REF_IMAGES = 8


def _bucket() -> int:
    return int(utcnow().timestamp()) // IDEMPOTENCY_WINDOW_S


def _idempotency_key(
    *,
    project_id: str,
    target_kind: str | None,
    target_id: str | None,
    provider: str,
    model: str,
    tier: str,
    aspect: str,
    prompt: str,
    ref_ids: list[str],
) -> str:
    raw = json.dumps(
        [project_id, target_kind, target_id, provider, model, tier, aspect, prompt, ref_ids],
        ensure_ascii=False,
    )
    digest = hashlib.sha256(raw.encode()).hexdigest()[:40]
    return f"{digest}-{_bucket()}"


async def _load_ref_images(
    session: AsyncSession, project_id: str, ref_ids: list[str]
) -> tuple[list[bytes], list[str]]:
    if not ref_ids:
        return [], []
    if len(ref_ids) > MAX_REF_IMAGES:
        raise ValidationError(
            f"参考图最多 {MAX_REF_IMAGES} 张，当前 {len(ref_ids)} 张",
            detail={"field": "reference_asset_ids", "max": MAX_REF_IMAGES},
        )
    rows = list(
        await session.scalars(
            select(Asset).where(
                Asset.id.in_(ref_ids),
                Asset.project_id == project_id,
                Asset.status == "ready",
            )
        )
    )
    if len(rows) != len(ref_ids):
        found = {a.id for a in rows}
        missing = [i for i in ref_ids if i not in found]
        raise NotFound(
            "参考图不存在或不属于该项目",
            detail={"missing": missing},
            hint="先上传素材，再用返回的 asset id 作为参考图",
        )

    by_id = {a.id: a for a in rows}
    datas: list[bytes] = []
    mimes: list[str] = []
    for rid in ref_ids:
        a = by_id[rid]
        datas.append(await object_store.aread_bytes(a.rel_path))
        mimes.append(a.mime or object_store.guess_mime(a.ext))
    return datas, mimes


async def _unit_points(
    session: AsyncSession, provider: str, model: str, tier: str, *, kind: str = "image"
) -> int:
    """单价。image 按张，video 按秒。

    档位必须参与匹配 —— 否则视频会一律取到第一条规则的分辨率价格
    （比如 768P 的任务被按 1080P 收费）。
    """
    from app.domain.models.pricing import PriceRule

    base = (
        PriceRule.provider == provider,
        PriceRule.model == model,
        PriceRule.kind == kind,
        PriceRule.enabled.is_(True),
    )
    rule = await session.scalar(select(PriceRule).where(*base, PriceRule.tier == tier))
    if rule is None:
        # 档位没单独定价时，退到该模型的第一条规则
        rule = await session.scalar(select(PriceRule).where(*base))

    if rule is not None:
        return int(rule.points)
    if kind == "video":
        return catalog.video_points_per_second(model, tier)
    return catalog.points_for(provider, model)


async def submit_image(
    session: AsyncSession,
    owner: AppUser,
    project_id: str,
    *,
    prompt: str,
    model: str | None = None,
    aspect_ratio: str | None = None,
    size: str | None = None,
    image_size: str | None = None,
    reference_asset_ids: list[str] | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
    provider_name: str | None = None,
    created_via: str = "ui",
    force: bool = False,
) -> GenerationTask:
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValidationError("提示词不能为空", detail={"field": "prompt"})
    if len(prompt) > 7000:
        raise ValidationError(
            f"提示词 {len(prompt)} 字符，超过单次上限 7000 字符",
            detail={"field": "prompt", "chars": len(prompt), "limit": 7000},
            hint="按压缩优先级精简：程度副词 → 次级人物出画 → 资产描述",
        )

    project = await project_service.get_project(session, owner.id, project_id)

    info = catalog.resolve_model(model or catalog.DEFAULT_IMAGE_MODEL)
    provider = (provider_name or str(info["provider"])).lower()
    model_name = str(info["model"])

    # 显式选了真实供应商却没配 key，要说清楚，不要偷偷降级成 mock
    api_key = await provider_service.get_api_key(session, provider)
    if provider != "mock" and not api_key:
        raise AppError(
            f"未配置 {provider} 的 API Key，无法调用真实出图接口",
            code="provider_not_configured",
            http_status=503,
            detail={"provider": provider},
            hint="到「管理后台 → 供应商」填 Key 即可，不用重启；或改用 mock-image-1 先验证流程",
        )

    tier = catalog.locked_tier(model_name) or (image_size or str(info["tier"]))
    aspect = (aspect_ratio or "9:16").strip()
    valid_aspects = info["aspects"]
    if aspect not in valid_aspects:
        raise ValidationError(
            f"{model_name} 不支持画幅 {aspect}",
            detail={"field": "aspect_ratio", "valid": valid_aspects},
            hint=f"可选：{' / '.join(valid_aspects)}",
        )

    ref_ids = list(reference_asset_ids or [])
    key = _idempotency_key(
        project_id=project_id,
        target_kind=target_kind,
        target_id=target_id,
        provider=provider,
        model=model_name,
        tier=tier,
        aspect=aspect,
        prompt=prompt,
        ref_ids=ref_ids,
    )
    if force:
        # 用户明确要"再出一张"，绕开幂等窗口
        key = f"{key}-f{uuid.uuid4().hex[:6]}"

    existing = await session.scalar(
        select(GenerationTask).where(GenerationTask.idempotency_key == key)
    )
    if existing is not None:
        if existing.status in ("failed", "cancelled"):
            # 失败/取消的不复用 —— 否则用户点"重试"永远拿到同一个失败任务
            key = f"{key}-{uuid.uuid4().hex[:6]}"
            log.info("上次任务 %s 已失败，换用新幂等键重试", existing.id)
        else:
            log.info("命中幂等窗口，复用任务 %s", existing.id)
            return existing

    # 参考图先读出来，读不到就在建任务前失败（此时还没扣分）
    ref_datas, ref_mimes = await _load_ref_images(session, project_id, ref_ids)

    unit = await _unit_points(session, provider, model_name, tier)
    points = unit

    params: dict[str, Any] = {
        "aspect_ratio": aspect,
        "tier": tier,
        "image_size": None if catalog.locked_tier(model_name) else image_size,
        "size": size,
        "has_refs": bool(ref_ids),
        "unit_points": unit,
    }

    task = GenerationTask(
        project_id=project_id,
        owner_id=owner.id,
        kind="image",
        provider=provider,
        model=model_name,
        status="queued",
        target_kind=target_kind,
        target_id=target_id,
        prompt=prompt,
        params_json=params,
        ref_asset_ids=ref_ids or None,
        points_estimated=points,
        created_via=created_via,
        deadline_at=utcnow() + timedelta(seconds=15 * 60),
    )
    task.idempotency_key = key
    session.add(task)
    await session.flush()  # 拿到 id 才能写预占流水

    reserved = await billing_service.reserve(
        session,
        owner.id,
        points,
        task_id=task.id,
        note=f"图片生成预占 · {model_name} {tier} · {project.name}",
    )
    task.points_reserved = reserved

    await session.commit()
    await session.refresh(task)
    log.info(
        "图片任务已建 id=%s model=%s points=%s refs=%s prompt=%s字",
        task.id,
        model_name,
        points,
        len(ref_ids),
        len(prompt),
    )
    return task


async def get_task(session: AsyncSession, task_id: str) -> GenerationTask:
    task = await session.get(GenerationTask, task_id)
    if task is None:
        raise NotFound("任务不存在", code="task_not_found")
    return task


async def get_owned_task(session: AsyncSession, owner: AppUser, task_id: str) -> GenerationTask:
    task = await get_task(session, task_id)
    if task.owner_id != owner.id and owner.role != "admin":
        raise Forbidden("无权访问该任务", code="task_forbidden")
    return task


async def list_tasks(
    session: AsyncSession,
    owner: AppUser,
    project_id: str | None = None,
    *,
    status: str | None = None,
    kind: str | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
    limit: int = 30,
) -> list[GenerationTask]:
    stmt = select(GenerationTask).where(GenerationTask.owner_id == owner.id)
    if project_id:
        stmt = stmt.where(GenerationTask.project_id == project_id)
    if status:
        stmt = stmt.where(GenerationTask.status == status)
    if kind:
        stmt = stmt.where(GenerationTask.kind == kind)
    if target_kind:
        stmt = stmt.where(GenerationTask.target_kind == target_kind)
    if target_id:
        stmt = stmt.where(GenerationTask.target_id == target_id)
    stmt = stmt.order_by(GenerationTask.created_at.desc()).limit(min(limit, 200))
    return list(await session.scalars(stmt))


async def cancel_task(session: AsyncSession, owner: AppUser, task_id: str) -> GenerationTask:
    task = await get_owned_task(session, owner, task_id)
    if task.is_terminal:
        raise Conflict(
            f"任务已{'完成' if task.status == 'succeeded' else '结束'}，无法取消",
            code="task_already_finished",
            detail={"status": task.status},
        )

    # 供应商侧尽力取消，失败也要让本地终态一致（不能挂着）
    if task.provider_task_id:
        try:
            from app.providers import get_image_provider

            await get_image_provider(task.provider).cancel(task.provider_task_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("供应商取消失败（忽略）task=%s err=%s", task.id, exc)

    task.status = "cancelled"
    task.error_code = "cancelled_by_user"
    task.error_message = "用户主动取消"
    task.finished_at = utcnow()
    task.lease_owner = None
    task.lease_until = None

    if task.points_reserved > 0 and task.points_settled == 0:
        await billing_service.release(
            session,
            task.owner_id,
            task_id=task.id,
            reserved=task.points_reserved,
            note="任务取消退回预占",
        )
        task.points_reserved = 0

    await session.commit()
    await session.refresh(task)
    return task


async def stats(session: AsyncSession, project_id: str) -> dict[str, Any]:
    rows = await session.execute(
        select(GenerationTask.status, func.count())
        .where(GenerationTask.project_id == project_id)
        .group_by(GenerationTask.status)
    )
    by_status = {status: count for status, count in rows}
    total = sum(by_status.values())
    return {"total": total, "by_status": by_status}


def task_out(task: GenerationTask, *, asset_url: str | None = None, thumb_url: str | None = None) -> dict[str, Any]:
    return {
        "id": task.id,
        "project_id": task.project_id,
        "kind": task.kind,
        "provider": task.provider,
        "model": task.model,
        "status": task.status,
        "progress": task.progress,
        "target_kind": task.target_kind,
        "target_id": task.target_id,
        "prompt": task.prompt,
        "params": task.params_json or {},
        "ref_asset_ids": task.ref_asset_ids or [],
        "points_estimated": task.points_estimated,
        "points_reserved": task.points_reserved,
        "points_settled": task.points_settled,
        "asset_id": task.asset_id,
        "asset_url": asset_url,
        "thumb_url": thumb_url,
        "error_code": task.error_code,
        "error_message": task.error_message,
        "attempt": task.attempt,
        "deadline_at": task.deadline_at.isoformat() if task.deadline_at else None,
        "created_at": task.created_at.isoformat(),
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
    }


async def _assert_assets(
    session: AsyncSession, project_id: str, ids: list[str], *, field: str
) -> None:
    """只校验存在与归属，不读字节（视频参考图可能很多）。"""
    ids = [i for i in ids if i]
    if not ids:
        return
    rows = list(
        await session.scalars(
            select(Asset).where(
                Asset.id.in_(ids), Asset.project_id == project_id, Asset.status == "ready"
            )
        )
    )
    found = {a.id for a in rows}
    missing = [i for i in ids if i not in found]
    if missing:
        raise NotFound(
            "参考素材不存在或不属于该项目",
            detail={"field": field, "missing": missing},
            hint="先上传素材，再用返回的 asset id",
        )


async def _assert_asset_kind(
    session: AsyncSession,
    project_id: str,
    ids: list[str],
    *,
    expected: str,
    field: str,
) -> None:
    if not ids:
        return
    rows = list(
        await session.scalars(
            select(Asset).where(Asset.id.in_(ids), Asset.project_id == project_id)
        )
    )
    def matches(asset: Asset) -> bool:
        if asset.kind == expected:
            return True
        # 兼容修复前已生成的段视频：旧登记逻辑把所有生成物都写成 image，
        # 但 MIME 与角色仍能证明它是视频。
        if expected == "video":
            return asset.mime.startswith("video/") or asset.role == "segment_video"
        return False

    wrong = [asset.id for asset in rows if not matches(asset)]
    if wrong:
        raise ValidationError(
            f"{field} 只能使用{expected}素材",
            detail={"field": field, "asset_ids": wrong, "expected_kind": expected},
        )
    if expected == "audio":
        oversized = [asset.id for asset in rows if asset.bytes > 15 * 1024 * 1024]
        if oversized:
            raise ValidationError(
                "单个角色音色样本不能超过 15 MiB",
                detail={"field": field, "asset_ids": oversized},
                hint="裁剪成 5–20 秒的单人清晰对白后重新上传",
            )


async def submit_video(
    session: AsyncSession,
    owner: AppUser,
    project_id: str,
    *,
    prompt: str,
    model: str | None = None,
    resolution: str = "480P",
    ratio: str = "9:16",
    duration: int = 5,
    segment_id: str | None = None,
    target_kind: str | None = None,
    target_id: str | None = None,
    first_frame_asset_id: str | None = None,
    last_frame_asset_id: str | None = None,
    reference_asset_ids: list[str] | None = None,
    reference_video_asset_ids: list[str] | None = None,
    reference_audio_asset_ids: list[str] | None = None,
    mute_audio: bool = False,
    watermark: bool = False,
    provider_name: str | None = None,
    created_via: str = "ui",
    force: bool = False,
) -> GenerationTask:
    """提交视频生成。按「单价/秒 × 时长」预占。"""
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValidationError("提示词不能为空", detail={"field": "prompt"})
    if len(prompt) > 7000:
        raise ValidationError(
            f"提示词 {len(prompt)} 字符，超过单次上限 7000 字符",
            detail={"field": "prompt", "chars": len(prompt), "limit": 7000},
            hint="H3 的 7000 是合并封顶不是目标值；建议 350~500 词写满 15s 段",
        )

    project = await project_service.get_project(session, owner.id, project_id)

    info = catalog.resolve_video_model(model or catalog.DEFAULT_VIDEO_MODEL)
    model_name = str(info["model"])
    provider = (provider_name or str(info["provider"])).lower()

    # 参数先校验完再查 key —— 否则用户改参数时只会反复看到"没配 key"
    if resolution not in info["resolutions"]:
        raise ValidationError(
            f"{model_name} 不支持分辨率 {resolution}",
            detail={"field": "resolution", "valid": info["resolutions"]},
            hint=f"可选：{'、'.join(info['resolutions'])}（区分大小写）",
        )
    if ratio not in info["ratios"]:
        raise ValidationError(
            f"不支持画幅 {ratio}",
            detail={"field": "ratio", "valid": info["ratios"]},
        )
    valid_durations = [int(value) for value in (info.get("durations") or [])]
    if duration not in valid_durations:
        raise ValidationError(
            f"{model_name} 单段不支持 {duration}s",
            detail={"field": "duration", "valid": valid_durations, "value": duration},
            hint=f"可选时长：{' / '.join(str(value) for value in valid_durations)} 秒；长场次必须拆成多个 ≤15s 生成段",
        )

    ref_ids = [i for i in (reference_asset_ids or []) if i]
    ref_video_ids = [i for i in (reference_video_asset_ids or []) if i]
    ref_audio_ids = [i for i in (reference_audio_asset_ids or []) if i]
    if (first_frame_asset_id or last_frame_asset_id) and (
        ref_ids or ref_video_ids or ref_audio_ids
    ):
        raise ValidationError(
            "首尾帧模式不能与参考素材混用",
            detail={"field": "reference_asset_ids"},
            hint="首帧承接用 first_frame_asset_id；锁角色用 reference_asset_ids，二选一",
        )

    segment: StoryboardSegment | None = None
    if segment_id:
        segment = await session.get(StoryboardSegment, segment_id)
        if segment is None or segment.project_id != project_id:
            raise NotFound("分镜段不存在", detail={"segment_id": segment_id})
        if abs(float(segment.target_duration_s) - duration) > 0.5:
            raise ValidationError(
                f"提交时长 {duration}s 与分镜段目标 {segment.target_duration_s}s 不一致",
                code="segment_duration_mismatch",
                detail={"segment_target": float(segment.target_duration_s), "submitted": duration},
                hint="重新执行智能体拆镜；禁止静默缩短或拉长生成段",
            )

        # H3 支线必须提交原生三字段/六段式。任何旧页面或手工 API 直接传中文七段式，
        # 都在服务端被拦截，避免绕过前端的编译按钮。
        from app.domain.services import h3_prompt_service

        h3_mode = h3_prompt_service.mode_from_inputs(
            first_frame=first_frame_asset_id,
            last_frame=last_frame_asset_id,
            reference_ids=[*ref_ids, *ref_video_ids, *ref_audio_ids],
        )
        h3_issues = h3_prompt_service.validate_h3_text(prompt, mode=h3_mode, duration=duration)
        h3_failures = [item for item in h3_issues if item["severity"] == "fail"]
        if h3_failures:
            raise ValidationError(
                "H3 原生提示词未通过 H1~H15 门禁",
                code="h3_prompt_invalid",
                detail={"issues": h3_failures, "mode": h3_mode},
                hint="先调用 /segments/{segment_id}/h3-prompt 按当前素材模式重新编译",
            )

    effective_target_kind = "segment" if segment_id else (target_kind or None)
    effective_target_id = segment_id or target_id or None
    if not segment_id and effective_target_kind:
        if effective_target_kind != "voice_audition":
            raise ValidationError(
                "不支持的视频目标类型",
                detail={"field": "target_kind", "value": effective_target_kind},
            )
        if not effective_target_id:
            raise ValidationError(
                "音色样片缺少角色标识",
                detail={"field": "target_id"},
            )

    await _assert_assets(
        session, project_id, [first_frame_asset_id or "", last_frame_asset_id or ""], field="frame"
    )
    if len(ref_ids) > 9:
        raise ValidationError(
            f"参考图最多 9 张，当前 {len(ref_ids)} 张", detail={"field": "reference_asset_ids"}
        )
    await _assert_assets(session, project_id, ref_ids, field="reference_asset_ids")
    await _assert_asset_kind(
        session, project_id, ref_ids, expected="image", field="reference_asset_ids"
    )
    if len(ref_video_ids) > 3:
        raise ValidationError(
            f"参考视频最多 3 个，当前 {len(ref_video_ids)} 个",
            detail={"field": "reference_video_asset_ids"},
        )
    if len(ref_ids) + len(ref_video_ids) > 12:
        raise ValidationError(
            f"参考素材合计最多 12 个，当前 {len(ref_ids) + len(ref_video_ids)} 个",
            detail={"field": "reference_asset_ids"},
        )
    await _assert_assets(
        session, project_id, ref_video_ids, field="reference_video_asset_ids"
    )
    await _assert_asset_kind(
        session,
        project_id,
        ref_video_ids,
        expected="video",
        field="reference_video_asset_ids",
    )
    if len(ref_audio_ids) > 3:
        raise ValidationError(
            f"参考音频最多 3 个，当前 {len(ref_audio_ids)} 个",
            detail={"field": "reference_audio_asset_ids"},
            hint="单段出现超过 3 个有台词角色时，请重新拆分生成段",
        )
    if ref_audio_ids and not (ref_ids or ref_video_ids):
        raise ValidationError(
            "参考音频不能单独使用",
            detail={"field": "reference_audio_asset_ids"},
            hint="至少同时绑定一张人物/场景参考图或一个参考视频",
        )
    if len(ref_ids) + len(ref_video_ids) + len(ref_audio_ids) > 12:
        raise ValidationError(
            "参考图、视频和音频合计最多 12 个",
            detail={
                "field": "reference_asset_ids",
                "count": len(ref_ids) + len(ref_video_ids) + len(ref_audio_ids),
            },
        )
    await _assert_assets(
        session, project_id, ref_audio_ids, field="reference_audio_asset_ids"
    )
    await _assert_asset_kind(
        session,
        project_id,
        ref_audio_ids,
        expected="audio",
        field="reference_audio_asset_ids",
    )

    api_key = await provider_service.get_api_key(session, provider)
    if not api_key:
        raise AppError(
            f"未配置 {provider} 的 API Key，无法调用视频接口",
            code="provider_not_configured",
            http_status=503,
            detail={"provider": provider},
            hint="到「管理后台 → 供应商」填入 CompShare Key 即可，不用重启",
        )

    key = _idempotency_key(
        project_id=project_id,
        target_kind=effective_target_kind,
        target_id=effective_target_id,
        provider=provider,
        model=model_name,
        tier=resolution,
        aspect=ratio,
        prompt=prompt,
        ref_ids=[
            first_frame_asset_id or "",
            last_frame_asset_id or "",
            *ref_ids,
            *ref_video_ids,
            *ref_audio_ids,
        ],
    ) + f":{duration}s"
    if force:
        key = f"{key}-f{uuid.uuid4().hex[:6]}"

    existing = await session.scalar(
        select(GenerationTask).where(GenerationTask.idempotency_key == key)
    )
    if existing is not None:
        if existing.status in ("failed", "cancelled"):
            key = f"{key}-{uuid.uuid4().hex[:6]}"
        else:
            log.info("命中幂等窗口，复用视频任务 %s", existing.id)
            return existing

    per_second = await _unit_points(session, provider, model_name, resolution, kind="video")
    points = per_second * duration

    params: dict[str, Any] = {
        "resolution": resolution,
        "ratio": ratio,
        "duration": duration,
        "per_second_points": per_second,
        "tier": resolution,
        "first_frame_asset_id": first_frame_asset_id,
        "last_frame_asset_id": last_frame_asset_id,
        "reference_video_asset_ids": ref_video_ids,
        "reference_audio_asset_ids": ref_audio_ids,
        "mute_audio": mute_audio,
        "watermark": watermark,
        "platform_points_per_second": catalog.VIDEO_POINTS_PER_SECOND.get(resolution),
    }
    if segment is not None:
        params["h3_prompt_mode"] = h3_mode

    task = GenerationTask(
        project_id=project_id,
        owner_id=owner.id,
        kind="video",
        provider=provider,
        model=model_name,
        status="queued",
        target_kind=effective_target_kind,
        target_id=effective_target_id,
        prompt=prompt,
        params_json=params,
        ref_asset_ids=[*ref_ids, *ref_video_ids, *ref_audio_ids] or None,
        points_estimated=points,
        created_via=created_via,
        # 30s / 4K 的任务也可能跑很久，给足 30 分钟
        deadline_at=utcnow() + timedelta(minutes=30),
    )
    task.idempotency_key = key
    session.add(task)
    if segment is not None:
        # 记住这个生成段实际采用的模型参数，下一次打开或重试时恢复用户选择。
        segment.model = model_name
        segment.resolution = resolution
        segment.ratio = ratio
    await session.flush()

    reserved = await billing_service.reserve(
        session,
        owner.id,
        points,
        task_id=task.id,
        note=f"视频生成预占 · {model_name} {resolution} {duration}s · {project.name}",
    )
    task.points_reserved = reserved

    await session.commit()
    await session.refresh(task)
    log.info(
        "视频任务已建 id=%s %s/%ss/%s 预占 %s 点",
        task.id,
        resolution,
        duration,
        ratio,
        points,
    )
    return task
