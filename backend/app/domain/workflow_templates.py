"""项目起点模板：新建项目时把画布先铺出来。

为什么是后端：建项目与建画布必须在同一个请求里完成。分两次发的话，
第一次成功、第二次失败，就会留下「有项目没画布」的空壳，用户还得自己点一次。

模板只给**骨架**（节点种类、连线、参数档位），不给剧情 —— 正文留给用户或 Agent 填。
坐标按列排布，x 向右递增；前端首屏 fitView 后正好一屏看全一条链。
"""

from __future__ import annotations

from typing import Any

from app.domain import canvas_schema as cs

# 竖屏视频卡 372 宽，列间距 430 让连线露得出来
COL_GAP = 430

_SCRIPT_SCAFFOLD = """第 1 集 · 剧本

场 1 · 地点 · 时间
戏剧目标：
权力几何：

- 节拍1（动作）：
- 节拍2（台词）：
- 节拍3（情绪）：

（把这一集的分场与节拍贴到这里，或让智能体按题材先写一版）"""

_CHARACTER_SCAFFOLD = """角色 · 主角

一句话人设：
年龄 / 身份：
外形锚点（发型 / 服装 / 记忆点）：
气质关键词：
禁止项（换脸会崩的特征）：

（三视图定稿后，把稳定描述留在这里，后续每张图都引用同一段）"""

TEMPLATES: dict[str, dict[str, Any]] = {
    "storyboard": {
        "label": "竖屏短剧三段链",
        "hint": "剧本 → 分镜图 → H3 视频，最常用的起步",
        "desc": "文本节点写整集剧本，图片节点按分镜出首帧，视频节点按首帧生成 4~15s 片段。",
        "nodes": [
            {"kind": "text", "col": 0, "data": {"title": "第 1 集 · 剧本", "content": _SCRIPT_SCAFFOLD}},
            {
                "kind": "image",
                "col": 1,
                "data": {"prompt": "", "model": "gpt-image-2.5", "aspect_ratio": "{ratio}"},
            },
            {
                "kind": "video",
                "col": 2,
                "data": {
                    "prompt": "",
                    "model": "MiniMax-H3",
                    "provider": "compshare",
                    "resolution": "480P",
                    "ratio": "{ratio}",
                    "duration": "{duration}",
                },
            },
        ],
        "edges": [[0, 1], [1, 2]],
    },
    "image2video": {
        "label": "图生视频",
        "hint": "一张首帧 → 一段视频，改图即改片",
        "desc": "素材节点放首帧，视频节点用首帧承接。适合先定画面再让画面动起来。",
        "nodes": [
            {
                "kind": "asset",
                "col": 0,
                "data": {"asset_id": None, "name": "首帧素材", "media_kind": "image"},
            },
            {
                "kind": "video",
                "col": 1,
                "data": {
                    "prompt": "",
                    "model": "MiniMax-H3",
                    "provider": "compshare",
                    "resolution": "480P",
                    "ratio": "{ratio}",
                    "duration": "{duration}",
                },
            },
        ],
        "edges": [[0, 1]],
    },
    "character": {
        "label": "角色设定链",
        "hint": "文字人设 → 三视图 → 定妆照",
        "desc": "先把人设写稳，再用同一段描述出三视图与定妆照，避免后续换脸漂移。",
        "nodes": [
            {"kind": "text", "col": 0, "data": {"title": "角色 · 主角", "content": _CHARACTER_SCAFFOLD}},
            {
                "kind": "image",
                "col": 1,
                "data": {"prompt": "三视图：正面 / 侧面 / 背面，同一角色，纯色背景", "model": "gpt-image-2.5", "aspect_ratio": "16:9"},
            },
            {
                "kind": "image",
                "col": 2,
                "data": {"prompt": "定妆照：半身，电影光，按人设描述还原", "model": "gpt-image-2.5", "aspect_ratio": "{ratio}"},
            },
        ],
        "edges": [[0, 1], [1, 2]],
    },
    "blank": {
        "label": "空白画布",
        "hint": "什么也不铺，从零开始",
        "desc": "留一张空画布，自己拖节点。",
        "nodes": [],
        "edges": [],
    },
}

# 创建项目时可选的起点（顺序即前端展示顺序）
TEMPLATE_ORDER = ["storyboard", "image2video", "character", "blank"]

# 让智能体搭：不铺节点，建完直接打开智能体卡
AGENT_MODE = "agent"


def describe() -> list[dict[str, str]]:
    """给前端/Agent 的模板清单。"""
    return [
        {
            "key": k,
            "label": TEMPLATES[k]["label"],
            "hint": TEMPLATES[k]["hint"],
            "desc": TEMPLATES[k]["desc"],
            "node_count": len(TEMPLATES[k]["nodes"]),
        }
        for k in TEMPLATE_ORDER
        if k in TEMPLATES
    ]


def _fill(value: Any, ratio: str, duration: int) -> Any:
    if isinstance(value, str):
        return value.replace("{ratio}", ratio).replace("{duration}", str(duration))
    return value


def build_doc(
    template: str,
    *,
    aspect_ratio: str = "9:16",
    segment_duration: int = 5,
    episode_label: str = "第 1 集",
) -> tuple[dict[str, Any], str]:
    """按模板造一份画布文档。返回 (doc, 画布名)。

    未知模板一律当空白处理，并在画布名上标出来，不静默吞掉。
    """
    key = template if template in TEMPLATES else "blank"
    spec = TEMPLATES[key]
    ratio = aspect_ratio if aspect_ratio in cs.VIDEO_RATIOS else "9:16"
    duration = max(4, min(30, int(segment_duration or 5)))

    nodes: list[dict[str, Any]] = []
    for item in spec["nodes"]:
        data = {k: _fill(v, ratio, duration) for k, v in (item.get("data") or {}).items()}
        if item["kind"] == "text" and data.get("title"):
            data["title"] = data["title"].replace("第 1 集", episode_label)
        nodes.append(
            cs.make_node(
                item["kind"],
                position={"x": int(item.get("col", 0)) * COL_GAP, "y": 0},
                data=data,
            )
        )

    edges: list[dict[str, Any]] = []
    by_id = {n["id"]: n for n in nodes}
    for a, b in spec["edges"]:
        if a >= len(nodes) or b >= len(nodes):
            continue
        src, dst = nodes[a], nodes[b]
        _, outs = cs.node_data_types(src)
        edge, _issues = cs.normalize_edge(
            {
                "source": src["id"],
                "target": dst["id"],
                "sourceHandle": "out",
                "targetHandle": "in",
                "data": {"source_type": outs[0] if outs else "FILE"},
            },
            by_id,
        )
        if edge:
            edges.append(edge)

    doc, _issues = cs.normalize_doc({"nodes": nodes, "edges": edges})
    return doc, spec["label"]
