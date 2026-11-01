"""生成任务执行器。

单机方案，不引 Celery/Redis：
- 任务在 MySQL 里，`FOR UPDATE SKIP LOCKED` 取活，天然支持多 worker；
- **租约**（lease_until）保证进程被 kill 后任务能被重新捡起；
- 网络 IO 与数据库事务严格分开 —— 不在事务里下载几十 MB 的图。

一段任务的生命周期：
    queued --submit--> submitted --poll--> running --poll--> succeeded
                          |                    |
                          +---- failed <-------+
                                     |
                              release 预占积分
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.db.session import session_scope
from app.domain.models.asset import Asset
from app.domain.models.generation import GenerationTask
from app.domain.models.storyboard import StoryboardSegment, StoryboardShot
from app.domain.services import asset_service, billing_service, activity_log
from app.errors import AppError
from app.logging import get_logger
from app.providers import get_provider
from app.providers.base import ImageRequest, ProviderError_, TaskState
from app.providers.compshare_video import VideoRequest
from app.storage import object_store
from app.utils.ids import new_id

log = get_logger(__name__)

LEASE_BASE_S = 4
LEASE_MAX_S = 20
DEADLINE_SWEEP_S = 30
ACTIVE_STATUSES = ("queued", "submitted", "running")


class TaskRunner:
    def __init__(self, *, concurrency: int = 2, poll_interval: float = 1.0) -> None:
        self.worker_id = f"w-{uuid.uuid4().hex[:8]}"
        self.concurrency = concurrency
        self.poll_interval = poll_interval
        self._tasks: list[asyncio.Task] = []
        self._stopping = asyncio.Event()
        self._sweeper: asyncio.Task | None = None
        self.started_at: datetime | None = None
        self.processed = 0
        self.failed = 0

    # ---------------- 生命周期 ----------------

    async def start(self) -> None:
        self.started_at = utcnow()
        for i in range(self.concurrency):
            self._tasks.append(asyncio.create_task(self._loop(i), name=f"runner-{i}"))
        self._sweeper = asyncio.create_task(self._sweep_loop(), name="runner-sweeper")
        log.info("任务执行器已启动 worker=%s 并发=%s", self.worker_id, self.concurrency)

    async def stop(self) -> None:
        self._stopping.set()
        for t in self._tasks:
            t.cancel()
        if self._sweeper:
            self._sweeper.cancel()
        for t in [*self._tasks, *([self._sweeper] if self._sweeper else [])]:
            with contextlib.suppress(asyncio.CancelledError):
                await t
        log.info("任务执行器已停止")

    def health(self) -> dict[str, Any]:
        return {
            "worker": self.worker_id,
            "concurrency": self.concurrency,
            "processed": self.processed,
            "failed": self.failed,
            "running": sum(1 for t in self._tasks if not t.done()),
            "started_at": self.started_at.isoformat() if self.started_at else None,
        }

    # ---------------- 主循环 ----------------

    async def _loop(self, slot: int) -> None:
        while not self._stopping.is_set():
            try:
                task_id = await self._claim()
                if task_id is None:
                    await asyncio.sleep(self.poll_interval)
                    continue
                await self._process(task_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 单次处理失败不能拖垮 worker
                log.exception("worker[%s] 处理异常：%s", slot, exc)
                await asyncio.sleep(2)

    async def _claim(self) -> str | None:
        """认领一个待处理任务。租约到期或从未认领的都能拿。"""
        now = utcnow()
        async with session_scope() as session:
            stmt = (
                select(GenerationTask)
                .where(
                    GenerationTask.status.in_(ACTIVE_STATUSES),
                    or_(GenerationTask.lease_until.is_(None), GenerationTask.lease_until <= now),
                    or_(GenerationTask.deadline_at.is_(None), GenerationTask.deadline_at > now),
                )
                .order_by(GenerationTask.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            task = await session.scalar(stmt)
            if task is None:
                return None
            task.lease_owner = self.worker_id
            task.lease_until = now + timedelta(seconds=LEASE_BASE_S)
            await session.commit()
            return task.id

    async def _process(self, task_id: str) -> None:
        snapshot = await self._load(task_id)
        if snapshot is None:
            return
        kind, status, provider_name, provider_task_id = snapshot

        if status == "queued":
            await self._submit(task_id, provider_name, kind)
        elif provider_task_id:
            await self._poll(task_id, provider_name, provider_task_id, kind)
        else:
            # 数据不一致：已标记提交却没有供应商任务号，直接判死退款
            await self._fail(task_id, "orphan_task", "任务缺少供应商任务号，已终止", retryable=False)

    async def _load(self, task_id: str) -> tuple[str, str, str, str | None] | None:
        async with session_scope() as session:
            task = await session.get(GenerationTask, task_id)
            if task is None or task.is_terminal:
                return None
            return task.kind, task.status, task.provider, task.provider_task_id

    # ---------------- 供应商实例 ----------------

    async def _make_provider(self, name: str, kind: str):
        """key 与 base_url 从库里取 —— 管理员刚改完，下一个任务就生效。"""
        from app.domain.services import provider_service

        async with session_scope() as session:
            api_key = await provider_service.get_api_key(session, name)
            base_url = await provider_service.get_base_url(session, name)
        return get_provider(name, kind=kind, api_key=api_key, base_url=base_url)

    # ---------------- 提交 ----------------

    async def _submit(self, task_id: str, provider_name: str, kind: str) -> None:
        # 事务 A：只读，取出请求参数并读出参考图字节
        async with session_scope() as session:
            task = await session.get(GenerationTask, task_id)
            if task is None or task.status != "queued":
                return
            params = task.params_json or {}
            prompt = task.prompt
            model = task.model
            target_kind = task.target_kind
            target_id = task.target_id
            category = "video" if kind == "video" else "image"
            activity_log.record(
                category,
                "提交",
                f"{model} · 提示词 {len(prompt)} 字",
                status="pending",
                project_id=task.project_id,
                meta={"task_id": task.id, "target_kind": target_kind, "target_id": target_id},
            )
            if kind == "video":
                req = await _build_video_request(session, task, params)
            else:
                req = ImageRequest(
                    prompt=task.prompt,
                    model=task.model,
                    aspect_ratio=params.get("aspect_ratio"),
                    size=params.get("size"),
                    image_size=params.get("image_size"),
                )
                if task.ref_asset_ids:
                    rows = list(
                        await session.scalars(select(Asset).where(Asset.id.in_(task.ref_asset_ids)))
                    )
                    by_id = {a.id: a for a in rows}
                    for rid in task.ref_asset_ids:
                        a = by_id.get(rid)
                        if a is None:
                            continue
                        req.ref_images.append(await object_store.aread_bytes(a.rel_path))
                        req.ref_mimes.append(a.mime or "image/png")

        # 事务外：网络提交
        provider = await self._make_provider(provider_name, kind)
        try:
            provider_task_id = await provider.submit(req)
        except ProviderError_ as exc:
            await self._fail(task_id, exc.code, exc.message, retryable=_is_retryable(exc))
            return
        except Exception as exc:  # noqa: BLE001
            await self._fail(task_id, "submit_error", str(exc), retryable=False)
            return

        # 事务 B：写回供应商任务号
        async with session_scope() as session:
            task = await session.get(GenerationTask, task_id)
            if task is None:
                return
            task.provider_task_id = provider_task_id
            task.status = "submitted"
            task.attempt += 1
            task.submitted_at = utcnow()
            task.lease_until = utcnow() + timedelta(seconds=LEASE_BASE_S)
            await session.commit()
        log.info("任务已提交 id=%s kind=%s provider_task=%s", task_id, kind, provider_task_id)

    # ---------------- 轮询 ----------------

    async def _poll(
        self, task_id: str, provider_name: str, provider_task_id: str, kind: str
    ) -> None:
        provider = await self._make_provider(provider_name, kind)
        try:
            state = await provider.poll(provider_task_id)
        except ProviderError_ as exc:
            await self._fail(task_id, exc.code, exc.message, retryable=_is_retryable(exc))
            return

        if state.status == "failed":
            await self._fail(
                task_id,
                state.error_code or "provider_failed",
                state.error_message or "供应商返回失败",
                retryable=False,
            )
            return

        if state.status in ("queued", "running"):
            await self._touch_progress(task_id, state)
            return

        # 成功：立刻下载（图片 URL 只活 5 小时，晚一步就没了）
        if not state.url:
            await self._fail(task_id, "no_output_url", "供应商成功但未返回产物地址", retryable=False)
            return

        try:
            data = await provider.fetch(state.url)
        except ProviderError_ as exc:
            await self._fail(task_id, exc.code, exc.message, retryable=True)
            return
        except Exception as exc:  # noqa: BLE001
            await self._fail(task_id, "download_error", str(exc), retryable=True)
            return

        await self._succeed(task_id, state, data)

    async def _touch_progress(self, task_id: str, state: TaskState) -> None:
        async with session_scope() as session:
            task = await session.get(GenerationTask, task_id)
            if task is None or task.is_terminal:
                return
            task.status = "running" if state.status == "running" else task.status
            task.progress = max(task.progress, state.progress)
            # 渐进退避，避免每 4 秒打一次供应商
            backoff = min(LEASE_MAX_S, LEASE_BASE_S + task.attempt * 2)
            task.lease_until = utcnow() + timedelta(seconds=backoff)
            await session.commit()

    # ---------------- 成功落盘 ----------------

    async def _succeed(self, task_id: str, state: TaskState, data: bytes) -> None:
        # 元信息先读出来（项目/目标/提示词），落盘时不持事务
        async with session_scope() as session:
            task = await session.get(GenerationTask, task_id)
            if task is None or task.is_terminal:
                return
            project_id = task.project_id
            owner_id = task.owner_id
            prompt = task.prompt
            model = task.model
            provider = task.provider
            kind = task.kind
            target_kind = task.target_kind
            target_id = task.target_id
            reserved = task.points_reserved
            points_estimated = task.points_estimated
            provider_task_id = task.provider_task_id
            params = task.params_json or {}

        mime = _sniff_media_mime(data)

        asset_id = new_id()
        try:
            stored = await object_store.aput_bytes(project_id, asset_id, data, mime=mime)
        except AppError as exc:
            await self._fail(task_id, exc.code, exc.message, retryable=False)
            return

        if kind == "video":
            role = "voice_audition" if target_kind == "voice_audition" else "segment_video"
            label = (
                f"人物音色样片 · {model} {params.get('resolution', '')}"
                if target_kind == "voice_audition"
                else f"{model} {params.get('resolution', '')} · {prompt[:32]}"
            )
        else:
            role = (
                "keyframe"
                if target_kind == "shot"
                else "storyboard"
                if target_kind == "storyboard"
                else "other"
            )
            label = f"{model} · {prompt[:40]}"
        expires = utcnow() + timedelta(hours=5)

        async with session_scope() as session:
            task = await session.get(GenerationTask, task_id)
            if task is None or task.is_terminal:
                # 极端情况：下载期间任务被取消，把已落盘的文件清掉
                await object_store.adelete(stored.rel_path)
                return

            await asset_service.register_generated(
                session,
                project_id=project_id,
                owner_id=owner_id,
                asset_id=asset_id,
                stored=stored,
                task_id=task_id,
                kind=kind,
                role=role,
                name=label,
                target_kind=target_kind,
                target_id=target_id,
                remote_url=state.url,
                remote_expires_at=expires,
                meta={
                    "provider": provider,
                    "model": model,
                    "kind": kind,
                    "tier": params.get("tier"),
                    "aspect_ratio": params.get("aspect_ratio") or params.get("ratio"),
                    "duration": params.get("duration"),
                    "prompt": prompt,
                    "provider_task_id": provider_task_id,
                    "usage_seconds": state.usage_seconds,
                },
            )

            # 分镜图回写镜头，前端立刻能看到
            if target_kind == "shot" and target_id:
                shot = await session.get(StoryboardShot, target_id)
                if shot is not None:
                    shot.keyframe_asset_id = asset_id

            # 段成片回写段
            if target_kind == "segment" and target_id:
                seg = await session.get(StoryboardSegment, target_id)
                if seg is not None:
                    seg.render_asset_id = asset_id

            task.status = "succeeded"
            task.progress = 100
            task.asset_id = asset_id
            task.finished_at = utcnow()
            task.lease_owner = None
            task.lease_until = None
            task.error_code = None
            task.error_message = None

            # 视频按实际用量重算：供应商可能提前结束，少扣的部分要退
            actual = points_estimated
            if kind == "video":
                per_second = int(params.get("per_second_points") or 0)
                seconds = state.usage_seconds or params.get("duration")
                if per_second and seconds:
                    actual = per_second * max(1, int(round(float(seconds))))

            settled = await billing_service.settle(
                session,
                owner_id,
                task_id=task_id,
                reserved=reserved,
                actual=actual,
                note=f"{'视频' if kind == 'video' else '图片'}生成结算 · {model}",
            )
            task.points_settled = settled["charged"]
            task.points_reserved = 0
            await session.commit()

        category = "video" if kind == "video" else "image"
        activity_log.record(
            category,
            "完成",
            f"{model} · {len(data) // 1024}KB · 扣 {task.points_settled} 点",
            status="ok",
            project_id=project_id,
            meta={"task_id": task_id, "target_kind": target_kind, "target_id": target_id},
        )
        self.processed += 1
        log.info(
            "任务完成 id=%s kind=%s asset=%s %sKB 扣 %s 点",
            task_id,
            kind,
            asset_id,
            len(data) // 1024,
            task.points_settled,
        )

    # ---------------- 失败与重试 ----------------

    async def _fail(self, task_id: str, code: str, message: str, *, retryable: bool) -> None:
        async with session_scope() as session:
            task = await session.get(GenerationTask, task_id)
            if task is None or task.is_terminal:
                return

            # 可重试错误先退回队列，最多 2 次，之后判死
            if retryable and task.attempt < 2:
                task.attempt += 1
                task.status = "queued" if task.provider_task_id is None else "submitted"
                task.error_code = code
                task.error_message = message[:1000]
                task.lease_until = utcnow() + timedelta(seconds=5 * task.attempt)
                await session.commit()
                log.warning(
                    "任务失败将重试 id=%s 第 %s 次 code=%s", task_id, task.attempt, code
                )
                return

            task.status = "failed"
            task.error_code = code
            task.error_message = message[:1000]
            task.finished_at = utcnow()
            task.lease_owner = None
            task.lease_until = None
            reserved = task.points_reserved
            if reserved > 0 and task.points_settled == 0:
                await billing_service.release(
                    session,
                    task.owner_id,
                    task_id=task_id,
                    reserved=reserved,
                    note="生成失败退回预占",
                )
                task.points_reserved = 0
            await session.commit()
            kind = task.kind
            model = task.model
            project_id = task.project_id

        category = "video" if kind == "video" else "image"
        activity_log.record(
            category,
            "失败",
            f"{model} · {code}：{message[:80]}",
            status="fail",
            project_id=project_id,
            meta={"task_id": task_id},
        )
        self.failed += 1
        log.warning("任务失败 id=%s code=%s msg=%s", task_id, code, message[:200])

    # ---------------- 超时清扫 ----------------

    async def _sweep_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                await asyncio.sleep(DEADLINE_SWEEP_S)
                await self.sweep_expired()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("清扫异常：%s", exc)

    async def sweep_expired(self) -> int:
        """把超过 deadline 还在跑的任务判死并退款，避免任务永久悬空。"""
        now = utcnow()
        async with session_scope() as session:
            rows = list(
                await session.scalars(
                    select(GenerationTask).where(
                        GenerationTask.status.in_(ACTIVE_STATUSES),
                        GenerationTask.deadline_at.is_not(None),
                        GenerationTask.deadline_at <= now,
                    )
                )
            )
            for task in rows:
                task.status = "failed"
                task.error_code = "deadline_exceeded"
                task.error_message = "任务超时未完成，已自动判失败并退回积分"
                task.finished_at = now
                task.lease_owner = None
                task.lease_until = None
                if task.points_reserved > 0 and task.points_settled == 0:
                    await billing_service.release(
                        session,
                        task.owner_id,
                        task_id=task.id,
                        reserved=task.points_reserved,
                        note="任务超时退回预占",
                    )
                    task.points_reserved = 0
            await session.commit()

        if rows:
            log.warning("清扫了 %s 个超时任务", len(rows))
        return len(rows)


def _is_retryable(exc: ProviderError_) -> bool:
    """只有网络/上游 5xx 值得重试；参数错、鉴权错重试也是白搭。"""
    if exc.code in {"provider_unreachable", "provider_unavailable", "download_failed"}:
        return True
    if exc.status is not None and exc.status >= 500:
        return True
    if exc.status == 429:
        return True
    return False


def _sniff_media_mime(data: bytes) -> str:
    """按文件头判类型，别信供应商报的 content-type。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    # ISO BMFF（mp4 / mov）：第 4~8 字节是 'ftyp'
    if data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in (b"qt  ",):
            return "video/quicktime"
        return "video/mp4"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm"
    return "application/octet-stream"


async def _build_video_request(
    session: AsyncSession, task: GenerationTask, params: dict[str, Any]
) -> VideoRequest:
    """把库里的资产 ID 读成字节，拼成 H3 的请求体。"""
    req = VideoRequest(
        prompt=task.prompt,
        model=task.model,
        resolution=str(params.get("resolution") or "480P"),
        duration=int(params.get("duration") or 5),
        ratio=str(params.get("ratio") or "9:16"),
        mute_audio=bool(params.get("mute_audio")),
        watermark=bool(params.get("watermark")),
    )

    async def _load(asset_id: str | None) -> tuple[bytes | None, str]:
        if not asset_id:
            return None, ""
        asset = await session.get(Asset, asset_id)
        if asset is None:
            return None, ""
        return await object_store.aread_bytes(asset.rel_path), asset.mime or "image/png"

    first, first_mime = await _load(params.get("first_frame_asset_id"))
    if first:
        req.first_frame, req.first_frame_mime = first, first_mime

    last, last_mime = await _load(params.get("last_frame_asset_id"))
    if last:
        req.last_frame, req.last_frame_mime = last, last_mime

    reference_video_ids = {
        str(value) for value in (params.get("reference_video_asset_ids") or []) if value
    }
    reference_audio_ids = {
        str(value) for value in (params.get("reference_audio_asset_ids") or []) if value
    }
    for rid in task.ref_asset_ids or []:
        data, mime = await _load(rid)
        if data:
            if rid in reference_video_ids:
                req.ref_videos.append(data)
                req.ref_video_mimes.append(mime or "video/mp4")
            elif rid in reference_audio_ids:
                req.ref_audios.append(data)
                req.ref_audio_mimes.append(mime or "audio/mpeg")
            else:
                req.ref_images.append(data)
                req.ref_mimes.append(mime)

    return req


runner: TaskRunner | None = None


def get_runner() -> TaskRunner:
    global runner
    if runner is None:
        runner = TaskRunner(concurrency=2)
    return runner


async def start_runner() -> TaskRunner:
    r = get_runner()
    await r.start()
    return r


async def stop_runner() -> None:
    global runner
    if runner is not None:
        await runner.stop()
        runner = None
