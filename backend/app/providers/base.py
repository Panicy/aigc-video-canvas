"""供应商适配层的统一契约。

两家的参数名、状态枚举、返回结构都不一样。上层业务只认这里的
`submit → poll → fetch` 三段式，差异全部收敛在各自的实现里。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

TaskStatus = Literal["queued", "running", "succeeded", "failed"]


@dataclass(slots=True)
class ImageRequest:
    prompt: str
    model: str
    aspect_ratio: str | None = None
    size: str | None = None
    image_size: str | None = None
    # 参考图原始字节；传了就是图生图
    ref_images: list[bytes] = field(default_factory=list)
    ref_mimes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TaskState:
    status: TaskStatus
    progress: int = 0
    url: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    # 供应商回报的实际用量（视频按秒计费时用它结算）
    usage_seconds: float | None = None
    # 供应商原始返回，落库便于溯源
    raw: dict[str, Any] = field(default_factory=dict)


class ProviderError_(Exception):
    """供应商层内部异常，由上层翻译成 AppError。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "provider_error",
        status: int | None = None,
        body: Any = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.body = body
        self.hint = hint


class ImageProvider(ABC):
    """图片生成供应商。视频供应商在 P5 按同样形态扩。"""

    name: str = "base"
    # 提交后多久算超时（秒），超时直接判失败退款
    default_timeout_s: int = 300

    @abstractmethod
    async def submit(self, req: ImageRequest) -> str:
        """提交任务，返回供应商侧 task id。"""

    @abstractmethod
    async def poll(self, provider_task_id: str) -> TaskState:
        """查询任务。必须把各家状态映射到 TaskStatus 四态。"""

    @abstractmethod
    async def fetch(self, url: str) -> bytes:
        """下载产物。图片 URL 只有 5 小时有效期，必须立刻拿到字节。"""

    async def cancel(self, provider_task_id: str) -> bool:  # noqa: ARG002
        """尽力取消。供应商不支持就返回 False，由本地置 cancelled。"""
        return False


def normalize_status(raw: str) -> TaskStatus:
    """把五花八门的状态字符串归一到四态。"""
    s = (raw or "").strip().lower()
    if s in {"succeeded", "success", "completed", "complete", "done", "finished"}:
        return "succeeded"
    if s in {"failed", "failure", "error", "cancelled", "canceled", "blocked", "rejected"}:
        return "failed"
    if s in {"running", "in_progress", "processing", "generating", "moderating"}:
        return "running"
    return "queued"
