"""Mock 图片供应商：没有 API Key 时也能把「提交 → 轮询 → 落盘 → 结算」整条链路跑通。

不是摆设。它证明了队列、计费、落盘、SSE 这些**平台自己的**逻辑是对的，
一旦填入真 key 只需换 provider，业务代码一行不改。

任务 ID 自带语义：`mock-<随机>`；进程重启后查不到上下文也能重新出一张占位图，
所以「重启后续跑」这条验收同样能验。
"""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from io import BytesIO
from typing import Any

from app.logging import get_logger
from app.providers.base import ImageProvider, ImageRequest, ProviderError_, TaskState

log = get_logger(__name__)

_RATIO_SIZE = {
    "1:1": (640, 640),
    "16:9": (960, 540),
    "9:16": (540, 960),
    "4:3": (800, 600),
    "3:4": (600, 800),
    "3:2": (900, 600),
    "2:3": (600, 900),
    "5:4": (800, 640),
    "4:5": (640, 800),
    "21:9": (1008, 432),
    "auto": (768, 768),
}

# 提交时间戳，用来模拟排队 → 生成的耗时曲线
_JOBS: dict[str, float] = {}
_META: dict[str, dict[str, Any]] = {}

_FONT_CANDIDATES = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _font(size: int):  # type: ignore[no-untyped-def]
    from PIL import ImageFont

    for path in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _render(prompt: str, model: str, aspect: str, seed: str) -> bytes:
    from PIL import Image, ImageDraw

    w, h = _RATIO_SIZE.get(aspect, (768, 768))

    # 用 seed 派生一组稳定的暗色渐变，不同任务看起来不一样
    digest = hashlib.sha256(seed.encode()).digest()
    top = (30 + digest[0] % 40, 32 + digest[1] % 40, 44 + digest[2] % 50)
    bottom = (12 + digest[3] % 24, 14 + digest[4] % 24, 20 + digest[5] % 28)

    im = Image.new("RGB", (w, h), top)
    px = im.load()
    for y in range(h):
        t = y / max(1, h - 1)
        row = (
            int(top[0] + (bottom[0] - top[0]) * t),
            int(top[1] + (bottom[1] - top[1]) * t),
            int(top[2] + (bottom[2] - top[2]) * t),
        )
        for x in range(w):
            px[x, y] = row

    draw = ImageDraw.Draw(im, "RGBA")
    pad = max(16, w // 24)

    # 三分构图线 —— 让占位图带点分镜稿的意味
    guide = (255, 255, 255, 26)
    for i in (1, 2):
        draw.line([(w * i // 3, 0), (w * i // 3, h)], fill=guide, width=1)
        draw.line([(0, h * i // 3), (w, h * i // 3)], fill=guide, width=1)

    f_title = _font(max(18, w // 26))
    f_body = _font(max(13, w // 42))
    f_meta = _font(max(11, w // 56))

    # prompt 先折行，信息框高度按内容算，空图不留大片黑块
    line_chars = max(10, int((w - pad * 4) / (f_body.size * 0.62)))
    lines: list[str] = []
    for para in (prompt or "(empty prompt)").splitlines() or [""]:
        for i in range(0, len(para), line_chars):
            lines.append(para[i : i + line_chars])
            if len(lines) >= 5:
                break
        if len(lines) >= 5:
            break

    head_h = f_title.size + 34
    body_h = len(lines) * (f_body.size + 6)
    box_h = head_h + body_h + 20
    box_top = h - box_h - pad

    draw.rounded_rectangle(
        (pad, box_top, w - pad, h - pad),
        radius=14,
        fill=(0, 0, 0),
        outline=(90, 110, 140),
        width=2,
    )

    draw.text((pad * 2, box_top + 12), "MOCK IMAGE", font=f_title, fill=(120, 200, 160))
    draw.text((pad * 2, box_top + 12 + f_title.size + 4), f"{w}×{h} · {aspect} · {model}", font=f_meta, fill=(150, 160, 180))

    y = box_top + head_h
    for line in lines:
        draw.text((pad * 2, y), line, font=f_body, fill=(226, 232, 240))
        y += f_body.size + 6

    # 角标：故意画上，提醒这不是真的成品图
    draw.text((pad, pad), "MOCK / NOT FOR PRODUCTION", font=f_meta, fill=(214, 128, 128))

    buf = BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


class MockImageProvider(ImageProvider):
    name = "mock"
    default_timeout_s = 120

    async def submit(self, req: ImageRequest) -> str:
        task_id = f"mock-{uuid.uuid4().hex[:12]}"
        _JOBS[task_id] = time.monotonic()
        _META[task_id] = {
            "prompt": req.prompt,
            "model": req.model,
            "aspect": req.aspect_ratio or "1:1",
        }
        log.info("mock 图片任务已创建 task=%s model=%s", task_id, req.model)
        await asyncio.sleep(0.05)
        return task_id

    async def poll(self, provider_task_id: str) -> TaskState:
        started = _JOBS.get(provider_task_id)
        if started is None:
            # 进程重启后丢了上下文：直接给成功，让恢复逻辑有东西可跑
            return TaskState(status="succeeded", progress=100, url=f"mock://image/{provider_task_id}")

        elapsed = time.monotonic() - started
        if elapsed < 1.2:
            return TaskState(status="queued", progress=5)
        if elapsed < 2.4:
            return TaskState(status="running", progress=int(20 + (elapsed - 1.2) * 50))
        return TaskState(status="succeeded", progress=100, url=f"mock://image/{provider_task_id}")

    async def fetch(self, url: str) -> bytes:
        task_id = url.rsplit("/", 1)[-1]
        meta = _META.get(task_id) or {}
        return _render(
            str(meta.get("prompt") or "mock image"),
            str(meta.get("model") or "mock-image-1"),
            str(meta.get("aspect") or "1:1"),
            task_id,
        )

    async def cancel(self, provider_task_id: str) -> bool:
        _JOBS.pop(provider_task_id, None)
        return True


def raise_if_misused() -> None:
    raise ProviderError_("mock provider 不应被当作生产供应商")
