"""小扳手 xibapi 图片供应商。

它的接口长得像 OpenAI 的视频接口（复用 `/v1/videos`），但产出是图。
两个必须记住的坑：
1. 完成态地址在**顶层 `url`**，不在 `metadata.image_url` 里；
2. 那个 URL **只活 5 小时** —— 拿到就必须立刻下载落盘，不能只存链接。
"""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

import httpx

from app.config import settings
from app.logging import get_logger
from app.providers.base import ImageProvider, ImageRequest, ProviderError_, TaskState, normalize_status

log = get_logger(__name__)

MAX_REF_IMAGES = 8


def _data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


class XibapiImageProvider(ImageProvider):
    name = "xibapi"
    default_timeout_s = 300

    def __init__(self, *, base_url: str | None = None, api_key: str | None = None) -> None:
        self.base_url = (base_url or settings.xibapi_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.xibapi_api_key

    # trust_env=False：本机的 HTTP_PROXY 会劫持到 127.0.0.1:57565，打国内接口反而绕远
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
            raise ProviderError_(
                "未配置 XIBAPI_API_KEY",
                code="provider_not_configured",
            )

    async def submit(self, req: ImageRequest) -> str:
        self._require_key()

        body: dict[str, Any] = {"model": req.model, "prompt": req.prompt}
        if req.size:
            body["size"] = req.size
        elif req.aspect_ratio:
            body["aspect_ratio"] = req.aspect_ratio
        # image_size 与 resolution 等价，只传一个
        if req.image_size and not req.size:
            body["image_size"] = req.image_size

        if req.ref_images:
            if len(req.ref_images) > MAX_REF_IMAGES:
                raise ProviderError_(
                    f"参考图最多 {MAX_REF_IMAGES} 张，当前 {len(req.ref_images)} 张",
                    code="too_many_ref_images",
                )
            body["images"] = [
                _data_url(b, m or "image/png")
                for b, m in zip(req.ref_images, req.ref_mimes or ["image/png"] * len(req.ref_images))
            ]

        last: Exception | None = None
        for attempt in range(3):
            try:
                async with self._client(120) as client:
                    resp = await client.post("/v1/videos", json=body)
                if resp.status_code < 400:
                    data = resp.json()
                    task_id = data.get("id") or data.get("task_id")
                    if not task_id:
                        raise ProviderError_(
                            "供应商未返回任务 ID", code="bad_provider_response", body=data
                        )
                    log.info("xibapi 提交成功 task=%s model=%s", task_id, req.model)
                    return str(task_id)

                # 4xx 不重试（参数/k 错误重试也没用），5xx 与 429 才重试
                if resp.status_code < 500 and resp.status_code != 429:
                    raise ProviderError_(
                        f"图片提交失败（HTTP {resp.status_code}）",
                        code="provider_rejected",
                        status=resp.status_code,
                        body=_safe_json(resp),
                    )
                last = ProviderError_(
                    f"图片提交失败（HTTP {resp.status_code}）",
                    code="provider_unavailable",
                    status=resp.status_code,
                    body=_safe_json(resp),
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = ProviderError_(f"图片提交网络异常：{exc}", code="provider_unreachable")
            if attempt < 2:
                await asyncio.sleep(1.5 * (attempt + 1))

        raise last or ProviderError_("图片提交失败", code="provider_error")

    async def poll(self, provider_task_id: str) -> TaskState:
        self._require_key()
        try:
            async with self._client(45) as client:
                resp = await client.get(f"/v1/videos/{provider_task_id}")
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ProviderError_(f"轮询网络异常：{exc}", code="provider_unreachable") from exc

        if resp.status_code >= 400:
            raise ProviderError_(
                f"轮询失败（HTTP {resp.status_code}）",
                code="provider_rejected",
                status=resp.status_code,
                body=_safe_json(resp),
            )

        data = resp.json()
        status = normalize_status(str(data.get("status") or ""))

        url = data.get("url")
        if not url:
            meta = data.get("metadata") or {}
            url = meta.get("image_url") or meta.get("image")

        err = data.get("error") or {}
        progress = data.get("progress")
        try:
            progress_int = int(float(progress)) if progress is not None else 0
        except (TypeError, ValueError):
            progress_int = 0
        # 有些实现给 0~1 的小数，归一到 0~100
        if 0 < progress_int <= 1 and isinstance(progress, float):
            progress_int = int(progress * 100)

        failed = status == "failed"
        return TaskState(
            status=status,
            progress=max(0, min(100, progress_int)),
            url=url if status == "succeeded" else None,
            error_code=(str(err.get("code") or "") or None) if failed else None,
            error_message=(str(err.get("message") or "") or None) if failed else None,
            raw=data,
        )

    async def fetch(self, url: str) -> bytes:
        if url.startswith("data:"):
            _, _, payload = url.partition(",")
            return base64.b64decode(payload)

        last: Exception | None = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=180, trust_env=False, follow_redirects=True) as c:
                    resp = await c.get(url)
                if resp.status_code < 400:
                    return resp.content
                last = ProviderError_(
                    f"下载产物失败（HTTP {resp.status_code}）",
                    code="download_failed",
                    status=resp.status_code,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = ProviderError_(f"下载产物网络异常：{exc}", code="download_failed")
            if attempt < 2:
                await asyncio.sleep(2.0 * (attempt + 1))
        raise last or ProviderError_("下载产物失败", code="download_failed")


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except (json.JSONDecodeError, ValueError):
        return resp.text[:2000]
