"""七道前置锁的权威定义。

来源：short-drama-director V7.4.26 §〇
铁律：任一项用户未指定 = 任务不开始，禁止默认跳过。
C 锁与 I 锁明确废止了「未填就按默认走」的口子，所以这里必须有 required 校验。
"""

from __future__ import annotations

from typing import Any, Literal

# A 锁单段上限（秒）—— 多段任务判定式用
SEGMENT_MAX_SECONDS: dict[str, int] = {
    "seedance-2.5": 30,
    "seedance-2.0": 15,
    "minimax-h3": 15,
}

MODEL_LABELS: dict[str, str] = {
    "seedance-2.5": "Seedance 2.5",
    "seedance-2.0": "Seedance 2.0",
    "minimax-h3": "MiniMax H3（格式支线）",
}


def _opt(value: str, label: str, note: str = "") -> dict[str, str]:
    return {"value": value, "label": label, "note": note} if note else {
        "value": value,
        "label": label,
    }


# 按技能原文顺序排列，前端照此渲染
LOCK_DEFS: list[dict[str, Any]] = [
    {
        "key": "track",
        "code": "〇·0",
        "title": "赛道分流",
        "desc": "赛道未确认，不进入剧本层。全流程不再更改。",
        "required": True,
        "options": [
            _opt("domestic", "① 国内剧"),
            _opt("overseas", "② 海外剧", "额外挂载 sd-overseas-engine，第一句对白前建语言与风格合同"),
            _opt("narrative", "③ 解说叙事类", "脚本为旁白稿 VO，语速 4.5~6.5 字/秒"),
            _opt("other", "④ 其他", "广告片 / 宣传片 / PREVIS"),
        ],
    },
    {
        "key": "source",
        "code": "〇·1",
        "title": "素材来源",
        "desc": "与赛道正交可组合。③④ 需先出《对标情报卡》才放行。",
        "required": True,
        "options": [
            _opt("original", "① 原创"),
            _opt("adaptation", "② 改编（有原著）"),
            _opt("benchmark", "③ 对标爆款", "先出《对标情报卡》并经确认，再进剧本链"),
            _opt("hotspot", "④ 热点速成", "产出的是选题候选，不是单剧卡"),
        ],
    },
    {
        "key": "model_version",
        "code": "A",
        "title": "模型版本",
        "desc": "锁定后全流程提示词语法一律按该版本执行，禁止混写。三选一没有默认值。",
        "required": True,
        "options": [
            _opt("seedance-2.5", "① Seedance 2.5", "单段上限 30s；支持首尾帧与全能参考"),
            _opt("seedance-2.0", "② Seedance 2.0", "单段上限 15s；全面禁止首尾帧"),
            _opt("minimax-h3", "③ MiniMax H3", "格式支线，单段 4~15s，中文正文转 H3 原生结构"),
        ],
    },
    {
        "key": "aspect_ratio",
        "code": "B",
        "title": "画幅",
        "desc": "锁定后资产构图、分镜机位、提示词模板、API 回填全部按此执行。",
        "required": True,
        "options": [
            _opt("16:9", "16:9 横屏"),
            _opt("9:16", "9:16 竖屏"),
            _opt("21:9", "21:9 宽幕"),
        ],
    },
    {
        "key": "delivery",
        "code": "C",
        "title": "交付形态",
        "desc": "md 是唯一真相，看板由 md 编译。跳过 md 就没有看板。",
        "required": True,
        "options": [
            _opt("board", "① 只要离线看板"),
            _opt("md", "② 只要 markdown"),
            _opt("both", "③ 两者都交付"),
        ],
    },
    {
        "key": "splice_mode",
        "code": "D",
        "title": "段缝衔接",
        "desc": "仅多段任务适用。四项必须独立选择，禁止合并「①+②」。",
        "required": False,  # 由多段判定动态决定
        "multi_only": True,
        "options": [
            _opt("last_frame_hold", "① 末帧定格承接", "尾帧锚定法：段末写定格，截末帧作下段首帧"),
            _opt("hard_cut", "② 换机位硬切", "段缝两侧直接更换机位，零出图成本"),
            _opt("empty_shot", "③ 空镜过渡", "插 1~2s 带戏剧任务的空镜，单集 ≤3 处"),
            _opt("creative", "④ 技巧型转场", "相似动作/形状匹配/甩镜/闪白，单集 ≤3 处，同段不连用"),
        ],
    },
    {
        "key": "style_lock",
        "code": "I",
        "title": "画风锁",
        "desc": "必弹卡锁。选定即冻结，中途换风格 = 重开任务。",
        "required": True,
        "options": [
            _opt("recommend", "按你的推荐走", "用题材自动推荐的风格，不落段8/段9"),
            _opt("custom", "我自己描述", "口述建 STYLE_BIBLE"),
        ],
    },
]

LOCK_KEYS = [d["key"] for d in LOCK_DEFS]


def is_multi_segment(target_duration_s: int, model_version: str) -> bool:
    """技能原文唯一判定式：目标成片时长 ÷ A 锁单段上限 > 1。"""
    cap = SEGMENT_MAX_SECONDS.get(model_version)
    if not cap or target_duration_s <= 0:
        return False
    return target_duration_s / cap > 1


def required_keys(target_duration_s: int, model_version: str) -> list[str]:
    multi = is_multi_segment(target_duration_s, model_version)
    return [
        d["key"]
        for d in LOCK_DEFS
        if d["required"] or (d.get("multi_only") and multi)
    ]


def validate_locks(
    locks: dict[str, Any] | None, target_duration_s: int
) -> dict[str, Any]:
    """校验并归一化。返回规范化后的 locks。

    抛出 ValidationError 时 detail 里带缺失项与合法取值，供前端与 MCP Agent 一轮改对。
    """
    from app.errors import ValidationError

    locks = dict(locks or {})
    model_version = str(locks.get("model_version") or "")

    # 先校验 A 锁本身，否则无法判定多段
    if model_version and model_version not in SEGMENT_MAX_SECONDS:
        raise ValidationError(
            f"未知的模型版本：{model_version}",
            detail={"valid_values": list(SEGMENT_MAX_SECONDS)},
            hint="只能是 seedance-2.5 / seedance-2.0 / minimax-h3",
        )

    need = required_keys(target_duration_s, model_version)
    missing = [k for k in need if not str(locks.get(k) or "").strip()]

    if missing:
        defs = {d["key"]: d for d in LOCK_DEFS}
        raise ValidationError(
            "七道前置锁未锁完，不能进入剧本层",
            detail={
                "missing": [
                    {
                        "key": k,
                        "code": defs[k]["code"],
                        "title": defs[k]["title"],
                        "options": [o["value"] for o in defs[k]["options"]],
                    }
                    for k in missing
                ]
            },
            hint="任一项未指定都不允许默认跳过；D 锁在多段任务下必填",
        )

    # 枚举合法性
    for d in LOCK_DEFS:
        key = d["key"]
        val = locks.get(key)
        if not val:
            continue
        valid = {o["value"] for o in d["options"]}
        if val not in valid:
            raise ValidationError(
                f"「{d['title']}」取值不合法：{val}",
                detail={"field": key, "valid_values": sorted(valid)},
                hint=f"{d['code']} 锁只能是这些值之一",
            )

    # 单段任务不涉及 D 锁，清掉避免脏数据
    if not is_multi_segment(target_duration_s, model_version):
        locks.pop("splice_mode", None)

    return locks


def lock_summary(locks: dict[str, Any] | None, target_duration_s: int) -> dict[str, Any]:
    """给前端/MCP 的锁状态视图。"""
    locks = locks or {}
    model_version = str(locks.get("model_version") or "")
    need = required_keys(target_duration_s, model_version)
    missing = [k for k in need if not str(locks.get(k) or "").strip()]

    return {
        "locks": locks,
        "is_multi_segment": is_multi_segment(target_duration_s, model_version),
        "segment_max_seconds": SEGMENT_MAX_SECONDS.get(model_version),
        "target_duration_s": target_duration_s,
        "required": need,
        "missing": missing,
        "ready": len(missing) == 0,
    }


def definitions() -> list[dict[str, Any]]:
    return LOCK_DEFS


__all__ = [
    "LOCK_DEFS",
    "LOCK_KEYS",
    "SEGMENT_MAX_SECONDS",
    "MODEL_LABELS",
    "definitions",
    "is_multi_segment",
    "lock_summary",
    "required_keys",
    "validate_locks",
]
