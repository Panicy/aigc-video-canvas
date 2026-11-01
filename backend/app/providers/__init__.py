"""供应商注册表。上层只问「给我一个图片/视频供应商」，不关心是谁。

**不再自己读配置**：key 与 base_url 由调用方从 `provider_service` 取好传进来，
这样界面改完立刻生效，不必依赖进程启动时读到的环境变量。
"""

from __future__ import annotations

from app.config import settings
from app.logging import get_logger
from app.providers.base import ImageProvider, ImageRequest, ProviderError_, TaskState, normalize_status
from app.providers.compshare_video import CompshareVideoProvider, VideoRequest
from app.providers.mock_image import MockImageProvider
from app.providers.xibapi_image import XibapiImageProvider

log = get_logger(__name__)

__all__ = [
    "ImageProvider",
    "ImageRequest",
    "TaskState",
    "ProviderError_",
    "normalize_status",
    "VideoRequest",
    "CompshareVideoProvider",
    "get_image_provider",
    "get_provider",
]


def get_provider(
    name: str | None = None,
    *,
    kind: str = "image",
    api_key: str | None = None,
    base_url: str | None = None,
):
    """按名字取供应商。kind 决定回图片还是视频实例。

    `api_key=None` 表示"调用方没查库"，此时回落 `.env`（脚本/测试用得上）。
    """
    resolved = (name or "").strip().lower()

    if not resolved:
        if kind == "video":
            resolved = "compshare"
        else:
            resolved = "xibapi" if settings.xibapi_api_key else "mock"

    if resolved == "xibapi":
        return XibapiImageProvider(
            base_url=base_url,
            api_key=api_key if api_key is not None else settings.xibapi_api_key,
        )
    if resolved == "mock":
        return MockImageProvider()
    if resolved == "compshare":
        return CompshareVideoProvider(
            base_url=base_url,
            api_key=api_key if api_key is not None else settings.comp_share_api_key,
        )
    raise ProviderError_(f"未知的供应商：{name}", code="unknown_provider")


def get_image_provider(
    name: str | None = None, *, api_key: str | None = None, base_url: str | None = None
) -> ImageProvider:
    provider = get_provider(name, kind="image", api_key=api_key, base_url=base_url)
    if not isinstance(provider, ImageProvider):
        raise ProviderError_(f"{name} 不是图片供应商", code="provider_kind_mismatch")
    return provider
