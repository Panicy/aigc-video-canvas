"""模型目录与默认价目。

价格是**数据不是代码**：供应商调价只需改表，不用发版。
这里的默认值只在首次 seed 与重置时用。
"""

from __future__ import annotations

from typing import Any

# ---------------- 图片模型 ----------------


IMAGE_MODELS: list[dict[str, Any]] = [
    {
        "provider": "xibapi",
        "model": "gpt-image-2",
        "label": "gpt-image-2（1K）",
        "tier": "1K",
        "aspects": ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9"],
        "points": 10,
        "note": "日常分镜图性价比档",
    },
    {
        "provider": "xibapi",
        "model": "gpt-image-2-2K",
        "label": "gpt-image-2（2K）",
        "tier": "2K",
        "aspects": ["1:1", "16:9", "9:16", "4:3", "3:4", "21:9"],
        "points": 18,
        "note": "竖屏成片建议档",
    },
    {
        "provider": "xibapi",
        "model": "gpt-image-2-4K",
        "label": "gpt-image-2（4K）",
        "tier": "4K",
        "aspects": ["1:1", "16:9", "9:16", "21:9"],
        "points": 35,
        "note": "关键帧/封面用",
    },
    {
        "provider": "xibapi",
        "model": "gpt-image-2.5",
        "label": "gpt-image-2.5（仅 1K）",
        "tier": "1K",
        "aspects": ["1:1", "16:9", "9:16", "4:3", "3:4"],
        "points": 20,
        "note": "风格化更强，仅支持 1K",
    },
    {
        "provider": "xibapi",
        "model": "gpt-image-2.5-flare",
        "label": "gpt-image-2.5-flare",
        "tier": "1K",
        "aspects": ["1:1", "16:9", "9:16"],
        "points": 22,
        "note": "光效增强变体",
    },
    {
        "provider": "xibapi",
        "model": "gpt-image-2.5-sunburst",
        "label": "gpt-image-2.5-sunburst",
        "tier": "1K",
        "aspects": ["1:1", "16:9", "9:16"],
        "points": 22,
        "note": "暖调增强变体",
    },
    {
        "provider": "mock",
        "model": "mock-image-1",
        "label": "Mock 占位图",
        "tier": "1K",
        "aspects": ["1:1", "16:9", "9:16", "4:3", "3:4", "21:9"],
        "points": 1,
        "note": "链路自测，不产真实画面",
    },
]

DEFAULT_IMAGE_MODEL = "gpt-image-2"
MOCK_IMAGE_MODEL = "mock-image-1"

# ---------------- 视频模型（P5） ----------------

VIDEO_RESOLUTIONS = ["480P", "768P", "1080P", "2K", "4K"]
VIDEO_RATIOS = ["9:16", "16:9", "1:1", "4:3", "3:4", "21:9", "adaptive"]
# H3 接口接受整数秒。产品仍按老李技能把单个生成段锁在 15 秒内。
VIDEO_DURATIONS = list(range(4, 16))

# 点/秒。可按后台改（price_rule 里 unit=second）。
# 参考：H3 平台侧 480P=5 / 768P=10 / 1080P=19 / 2K=20 / 4K=22 积分每秒，
# 这里换算成平台点数（1 点 ≈ 0.01 元），留足毛利空间便于后续调价。
VIDEO_POINTS_PER_SECOND = {
    "480P": 30,
    "768P": 60,
    "1080P": 110,
    "2K": 130,
    "4K": 160,
}

VIDEO_MODELS: list[dict[str, Any]] = [
    {
        "provider": "compshare",
        "model": "MiniMax-H3",
        "label": "MiniMax H3（768P 原生 · 可超分至 4K）",
        "resolutions": VIDEO_RESOLUTIONS,
        "ratios": VIDEO_RATIOS,
        "durations": VIDEO_DURATIONS,
        "points_per_second": VIDEO_POINTS_PER_SECOND,
        "note": "480P / 768P 原生；1080P / 2K / 4K 为超分档；单次最长 15s",
    },
    {
        "provider": "compshare",
        "model": "minimax-h3-lite",
        "label": "MiniMax H3 Lite（更快更省）",
        "resolutions": ["480P", "768P", "1080P"],
        "ratios": VIDEO_RATIOS,
        "durations": VIDEO_DURATIONS,
        "points_per_second": {"480P": 18, "768P": 36, "1080P": 66},
        "note": "画质略降，适合草稿与批量试错",
    },
]

DEFAULT_VIDEO_MODEL = "MiniMax-H3"

# ---------------- LLM 模型（大脑） ----------------

LLM_MODELS: list[dict[str, Any]] = [
    {
        "provider": "xunfei",
        "model": "spark-x2.6",
        "label": "讯飞 spark-x2.6（推理模型）",
        "note": "默认。华北节点，推理在 reasoning_content",
    },
    {
        "provider": "deepseek",
        "model": "deepseek-chat",
        "label": "DeepSeek Chat（快速便宜）",
        "note": "OpenAI 兼容，适合快速草稿",
    },
]

DEFAULT_LLM_MODEL = "spark-x2.6"


def llm_model_map() -> dict[str, dict[str, Any]]:
    return {m["model"]: m for m in LLM_MODELS}


def resolve_llm_model(model: str) -> dict[str, Any]:
    from app.errors import ValidationError

    info = llm_model_map().get(model)
    if info is None:
        valid = "、".join(m["model"] for m in LLM_MODELS)
        raise ValidationError(
            f"未知的 LLM 模型：{model}",
            detail={"field": "model", "valid": list(llm_model_map())},
            hint=f"可选：{valid}",
        )
    return info


def llm_model_provider(model: str) -> str:
    """根据模型名反查供应商"""
    info = llm_model_map().get(model)
    return info.get("provider", "xunfei") if info else "xunfei"


def video_model_map() -> dict[str, dict[str, Any]]:
    return {m["model"]: m for m in VIDEO_MODELS}


def resolve_video_model(model: str) -> dict[str, Any]:
    from app.errors import ValidationError

    info = video_model_map().get(model)
    if info is None:
        valid = "、".join(m["model"] for m in VIDEO_MODELS)
        raise ValidationError(
            f"未知的视频模型：{model}",
            detail={"field": "model", "valid": list(video_model_map())},
            hint=f"可选：{valid}",
        )
    return info


def video_points_per_second(model: str, resolution: str) -> int:
    info = video_model_map().get(model) or {}
    table = info.get("points_per_second") or VIDEO_POINTS_PER_SECOND
    return int(table.get(resolution, VIDEO_POINTS_PER_SECOND.get(resolution, 60)))

# 模型名里已经写死档位，避免再单独传 image_size 造成冲突
_MODEL_TIER_LOCK = {
    "gpt-image-2-2K": "2K",
    "gpt-image-2-4K": "4K",
    "gpt-image-2.5": "1K",
    "gpt-image-2.5-flare": "1K",
    "gpt-image-2.5-sunburst": "1K",
}


def image_model_map() -> dict[str, dict[str, Any]]:
    return {m["model"]: m for m in IMAGE_MODELS}


def resolve_model(model: str) -> dict[str, Any]:
    from app.errors import ValidationError

    info = image_model_map().get(model)
    if info is None:
        valid = ", ".join(m["model"] for m in IMAGE_MODELS)
        raise ValidationError(
            f"未知的图片模型：{model}",
            detail={"field": "model", "valid": valid.split(", ")},
            hint=f"可选：{valid}",
        )
    return info


def points_for(provider: str, model: str) -> int:
    for m in IMAGE_MODELS:
        if m["provider"] == provider and m["model"] == model:
            return int(m["points"])
    return 10


def locked_tier(model: str) -> str | None:
    return _MODEL_TIER_LOCK.get(model)


def public_catalog() -> dict[str, Any]:
    return {
        "image": [
            {
                "provider": m["provider"],
                "model": m["model"],
                "label": m["label"],
                "tier": m["tier"],
                "aspects": m["aspects"],
                "points": m["points"],
                "note": m["note"],
            }
            for m in IMAGE_MODELS
        ],
        "video": [
            {
                "provider": m["provider"],
                "model": m["model"],
                "label": m["label"],
                "resolutions": m["resolutions"],
                "ratios": m["ratios"],
                "durations": m["durations"],
                "points_per_second": m["points_per_second"],
                "note": m["note"],
            }
            for m in VIDEO_MODELS
        ],
        "default_model": DEFAULT_IMAGE_MODEL,
        "mock_model": MOCK_IMAGE_MODEL,
        "default_video_model": DEFAULT_VIDEO_MODEL,
        "llm": [
            {
                "provider": m["provider"],
                "model": m["model"],
                "label": m["label"],
                "note": m["note"],
            }
            for m in LLM_MODELS
        ],
        "default_llm_model": DEFAULT_LLM_MODEL,
    }
