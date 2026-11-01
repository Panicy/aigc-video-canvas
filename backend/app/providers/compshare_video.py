"""CompShare / MiniMax-H3 视频供应商。

三个必须记住的语义（错了会赔钱或误判）：
1. **`running → queued` 是平台的自动重试，不是失败**。绝不能把它当终态，
   否则用户会拿到"失败"而平台其实还在跑，白退积分。
2. 首尾帧模式（`first_frame` / `last_frame`）**不能与参考素材混用**。
3. 参考素材上限：图 9 / 视频 3 / 音频 3，合计 ≤12；音频不能单独使用。

计费在平台侧按秒（480P=5、768P=10、1080P=19、2K=20、4K=22 积分/秒），
我们这边也按秒算，实际用量取返回里的 `usage.total_seconds`。
"""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.logging import get_logger
from app.providers.base import ProviderError_, TaskState

log = get_logger(__name__)

MODELS = ("MiniMax-H3", "minimax-h3-lite")
RESOLUTIONS = ("480P", "768P", "1080P", "2K", "4K")
RATIOS = ("adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16")
DURATION_MIN, DURATION_MAX = 4, 30

MAX_REF_IMAGES = 9
MAX_REF_VIDEOS = 3
MAX_REF_AUDIOS = 3
MAX_REFS_TOTAL = 12
MAX_REF_AUDIO_BYTES = 15 * 1024 * 1024

# 平台侧积分/秒，只用于给用户报价；实际扣费以我们自己 price_rule 为准
PLATFORM_POINTS_PER_SECOND = {"480P": 5, "768P": 10, "1080P": 19, "2K": 20, "4K": 22}

_TERMINAL_FAILED = {"failed", "cancelled", "blocked", "rejected"}


@dataclass(slots=True)
class VideoRequest:
    prompt: str
    model: str = "MiniMax-H3"
    resolution: str = "480P"
    duration: int = 5
    ratio: str = "16:9"
    first_frame: bytes | None = None
    first_frame_mime: str = "image/png"
    last_frame: bytes | None = None
    last_frame_mime: str = "image/png"
    ref_images: list[bytes] = field(default_factory=list)
    ref_mimes: list[str] = field(default_factory=list)
    ref_videos: list[bytes] = field(default_factory=list)
    ref_video_mimes: list[str] = field(default_factory=list)
    ref_audios: list[bytes] = field(default_factory=list)
    ref_audio_mimes: list[str] = field(default_factory=list)
    mute_audio: bool = False
    watermark: bool = False


def _data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def validate(req: VideoRequest) -> None:
    """提交前把规则校验一遍 —— 与其让上游 400，不如本地给中文原因。"""
    if req.model not in MODELS:
        raise ProviderError_(
            f"未知的视频模型：{req.model}",
            code="validation_error",
            hint=f"可选：{'、'.join(MODELS)}",
        )
    if req.resolution not in RESOLUTIONS:
        raise ProviderError_(
            f"分辨率取值非法：{req.resolution}",
            code="validation_error",
            hint=f"可选：{'、'.join(RESOLUTIONS)}（区分大小写）",
        )
    if req.ratio not in RATIOS:
        raise ProviderError_(
            f"画幅取值非法：{req.ratio}",
            code="validation_error",
            hint=f"可选：{'、'.join(RATIOS)}",
        )
    if not (DURATION_MIN <= req.duration <= DURATION_MAX):
        raise ProviderError_(
            f"时长必须在 {DURATION_MIN}~{DURATION_MAX} 秒之间，当前 {req.duration}s",
            code="validation_error",
            hint="超过 15s 建议拆段 —— 单段越长越容易人物漂移",
        )
    if not req.prompt.strip():
        raise ProviderError_("提示词不能为空", code="validation_error")

    has_frames = bool(req.first_frame or req.last_frame)
    has_refs = bool(req.ref_images or req.ref_videos or req.ref_audios)
    if has_frames and has_refs:
        raise ProviderError_(
            "首尾帧模式不能与参考素材混用",
            code="validation_error",
            hint="要么用首帧/尾帧做承接，要么用参考图锁角色；两者只能选一个",
        )
    if len(req.ref_images) > MAX_REF_IMAGES:
        raise ProviderError_(
            f"参考图最多 {MAX_REF_IMAGES} 张，当前 {len(req.ref_images)} 张",
            code="validation_error",
        )
    if len(req.ref_videos) > MAX_REF_VIDEOS:
        raise ProviderError_(
            f"参考视频最多 {MAX_REF_VIDEOS} 个，当前 {len(req.ref_videos)} 个",
            code="validation_error",
        )
    if len(req.ref_audios) > MAX_REF_AUDIOS:
        raise ProviderError_(
            f"参考音频最多 {MAX_REF_AUDIOS} 个，当前 {len(req.ref_audios)} 个",
            code="validation_error",
        )
    if req.ref_audios and not (req.ref_images or req.ref_videos):
        raise ProviderError_(
            "参考音频不能单独使用",
            code="validation_error",
            hint="至少同时绑定一张参考图或一个参考视频",
        )
    if any(len(data) > MAX_REF_AUDIO_BYTES for data in req.ref_audios):
        raise ProviderError_(
            "单个参考音频不能超过 15 MiB",
            code="validation_error",
            hint="裁剪成 5–20 秒的单人清晰对白后重新上传",
        )
    if len(req.ref_images) + len(req.ref_videos) + len(req.ref_audios) > MAX_REFS_TOTAL:
        raise ProviderError_(
            "参考素材合计最多 "
            f"{MAX_REFS_TOTAL} 个，当前 {len(req.ref_images) + len(req.ref_videos) + len(req.ref_audios)} 个",
            code="validation_error",
        )


class CompshareVideoProvider:
    name = "compshare"
    kind = "video"
    default_timeout_s = 900

    def __init__(self, *, base_url: str | None = None, api_key: str | None = None) -> None:
        self.base_url = (base_url or "https://cp.compshare.cn").rstrip("/")
        self.api_key = api_key or ""

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout,
            trust_env=False,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )

    def _require_key(self) -> None:
        if not self.api_key:
            raise ProviderError_("未配置 CompShare API Key", code="provider_not_configured")

    def _build_content(self, req: VideoRequest) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = [{"type": "text", "text": req.prompt}]
        if req.first_frame:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": _data_url(req.first_frame, req.first_frame_mime)},
                    "role": "first_frame",
                }
            )
        if req.last_frame:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": _data_url(req.last_frame, req.last_frame_mime)},
                    "role": "last_frame",
                }
            )
        for data, mime in zip(req.ref_images, req.ref_mimes or ["image/png"] * len(req.ref_images)):
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": _data_url(data, mime)},
                    "role": "reference_image",
                }
            )
        for data, mime in zip(
            req.ref_videos, req.ref_video_mimes or ["video/mp4"] * len(req.ref_videos)
        ):
            content.append(
                {
                    "type": "video_url",
                    "video_url": {"url": _data_url(data, mime)},
                    "role": "reference_video",
                }
            )
        for data, mime in zip(
            req.ref_audios, req.ref_audio_mimes or ["audio/mpeg"] * len(req.ref_audios)
        ):
            content.append(
                {
                    "type": "audio_url",
                    "audio_url": {"url": _data_url(data, mime)},
                    "role": "reference_audio",
                }
            )
        return content

    async def submit(self, req: VideoRequest) -> str:
        self._require_key()
        validate(req)

        body: dict[str, Any] = {
            "model": req.model,
            "content": self._build_content(req),
            "resolution": req.resolution,
            "duration": req.duration,
            "ratio": req.ratio,
            "aigc_watermark": req.watermark,
        }
        if req.mute_audio:
            body["mute_audio"] = True

        last: Exception | None = None
        for attempt in range(3):
            try:
                async with self._client(120) as client:
                    resp = await client.post("/minimax/v2/video_generation", json=body)
                if resp.status_code < 400:
                    data = resp.json()
                    task_id = data.get("task_id") or (data.get("task") or {}).get("id")
                    if not task_id:
                        raise ProviderError_(
                            "供应商未返回 task_id", code="bad_provider_response", body=data
                        )
                    log.info(
                        "H3 提交成功 task=%s %s/%ss/%s",
                        task_id,
                        req.resolution,
                        req.duration,
                        req.ratio,
                    )
                    return str(task_id)

                if resp.status_code < 500 and resp.status_code != 429:
                    raise ProviderError_(
                        f"视频提交失败（HTTP {resp.status_code}）",
                        code="provider_rejected",
                        status=resp.status_code,
                        body=_safe_json(resp),
                    )
                last = ProviderError_(
                    f"视频提交失败（HTTP {resp.status_code}）",
                    code="provider_unavailable",
                    status=resp.status_code,
                    body=_safe_json(resp),
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = ProviderError_(f"视频提交网络异常：{exc}", code="provider_unreachable")
            if attempt < 2:
                await asyncio.sleep(2.0 * (attempt + 1))

        raise last or ProviderError_("视频提交失败", code="provider_error")

    async def poll(self, provider_task_id: str) -> TaskState:
        self._require_key()
        try:
            async with self._client(60) as client:
                resp = await client.get(f"/minimax/v2/query/video_generation/{provider_task_id}")
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ProviderError_(f"视频轮询网络异常：{exc}", code="provider_unreachable") from exc

        if resp.status_code >= 400:
            raise ProviderError_(
                f"视频轮询失败（HTTP {resp.status_code}）",
                code="provider_rejected",
                status=resp.status_code,
                body=_safe_json(resp),
            )

        payload = resp.json()
        task = payload.get("task") or payload
        return parse_task(task)

    async def fetch(self, url: str) -> bytes:
        if url.startswith("data:"):
            _, _, payload = url.partition(",")
            return base64.b64decode(payload)

        last: Exception | None = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(
                    timeout=300, trust_env=False, follow_redirects=True
                ) as c:
                    resp = await c.get(url)
                if resp.status_code < 400:
                    return resp.content
                last = ProviderError_(
                    f"下载视频失败（HTTP {resp.status_code}）",
                    code="download_failed",
                    status=resp.status_code,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = ProviderError_(f"下载视频网络异常：{exc}", code="download_failed")
            if attempt < 2:
                await asyncio.sleep(3.0 * (attempt + 1))
        raise last or ProviderError_("下载视频失败", code="download_failed")

    async def cancel(self, provider_task_id: str) -> bool:
        self._require_key()
        try:
            async with self._client(30) as client:
                resp = await client.delete(f"/minimax/v2/video_generation/{provider_task_id}")
            return resp.status_code < 400
        except (httpx.TimeoutException, httpx.TransportError):
            return False


def _status_text(raw: str) -> str:
    return {
        "failed": "生成失败",
        "cancelled": "任务已取消",
        "blocked": "内容审核未通过，已被拦截",
        "rejected": "请求被拒绝，检查提示词是否触发限制",
    }.get(raw, raw)


def parse_task(task: dict[str, Any]) -> TaskState:
    """把 H3 的 task 对象映射成统一四态。

    **`running → queued` 是平台自动重试，不是失败** —— 这里把 queued 也归到
    "还在排队"，上层看到 queued 只会继续等，绝不会退款。
    """
    raw_status = str(task.get("status") or "queued").lower()

    if raw_status in _TERMINAL_FAILED:
        err = task.get("error") or {}
        return TaskState(
            status="failed",
            progress=0,
            error_code=str(err.get("code") or raw_status),
            error_message=str(err.get("message") or _status_text(raw_status)),
            raw=task,
        )

    if raw_status == "succeeded":
        content = task.get("content") or {}
        url = content.get("url") if isinstance(content, dict) else None
        usage = task.get("usage") or {}
        seconds = usage.get("total_seconds") or usage.get("duration")
        return TaskState(
            status="succeeded",
            progress=100,
            url=url,
            usage_seconds=float(seconds) if seconds else None,
            raw=task,
        )

    if raw_status == "running":
        return TaskState(status="running", progress=_guess_progress(task), raw=task)

    # scheduled / moderating / queued 都算排队
    return TaskState(status="queued", progress=_guess_progress(task), raw=task)


def _guess_progress(task: dict[str, Any]) -> int:
    """供应商不一定给进度，用剩余时间反推，给前端一个动的数字。"""
    remain = task.get("estimated_remaining_seconds")
    if remain is None:
        return 10
    try:
        r = float(remain)
    except (TypeError, ValueError):
        return 10
    return max(5, min(95, int(95 - r)))


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except (json.JSONDecodeError, ValueError):
        return resp.text[:2000]
