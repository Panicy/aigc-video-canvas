"""画布文档 schema：规范化、连线校验、ToonFlow 导入。

三条原则：

1. **导入不静默改坏**。认不出的节点、不兼容的连线都保留，只标 `issues`。
   用户导入的是工程文件，不是让我替他决定删什么。
2. **类型从端口推断**。连线合法性靠 handle 的 dataType 判断，
   不靠"节点类型配对表"——那样每加一种节点就要改矩阵。
3. **容错优先**。ToonFlow 的 `model` 是字符串化 JSON `"[\"apiMart\",\"seedance-2.5\"]"`、
   `resolution` 是小写 `"480p"`。这些都得兜住，否则导入直接 500。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

SCHEMA_VERSION = 1

# 端口数据类型。跟 ToonFlow 的 handles.dataType 同名，方便互转。
DATA_TYPES = ("STRING", "IMAGE", "VIDEO", "AUDIO", "FILE")

# 每种节点：输入端口接受什么、输出什么
NODE_SPECS: dict[str, dict[str, Any]] = {
    "text": {
        "label": "文本",
        "inputs": ["STRING"],
        "outputs": ["STRING"],
        "color": "#3b82f6",
    },
    "asset": {
        "label": "素材",
        "inputs": [],
        "outputs": ["IMAGE", "VIDEO", "AUDIO", "FILE"],
        "color": "#10b981",
    },
    "image": {
        "label": "图片生成",
        "inputs": ["STRING", "IMAGE"],
        "outputs": ["IMAGE"],
        "color": "#8b5cf6",
    },
    "video": {
        "label": "视频生成",
        "inputs": ["STRING", "IMAGE", "VIDEO", "AUDIO"],
        "outputs": ["VIDEO"],
        "color": "#f59e0b",
    },
    "compose": {
        "label": "合成",
        "inputs": ["VIDEO", "AUDIO"],
        "outputs": ["VIDEO"],
        "color": "#ec4899",
    },
    "agent": {
        "label": "Agent",
        "inputs": ["STRING"],
        "outputs": ["STRING"],
        "color": "#14b8a6",
    },
    "unknown": {
        "label": "未识别",
        "inputs": DATA_TYPES,
        "outputs": DATA_TYPES,
        "color": "#6b7280",
    },
}

# 视频节点支持的档位（与 catalog / compshare provider 对齐）
VIDEO_RESOLUTIONS = ["480P", "768P", "1080P", "2K", "4K"]
VIDEO_RATIOS = ["adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]
VIDEO_DURATIONS = [4, 5, 6, 8, 10, 12, 15]

# 机位预设：景别 + 视角 + 运镜 的组合。
# 对齐 beefTV「3D 导演台」那套机位名（正面中景 / 侧面跟拍 / 45°俯拍 / 低角度仰拍 / 过肩 / 鸟瞰…），
# 但**每个都由 M1 校验过**：中景/全景不允许 90° 侧拍，所以侧面跟拍用的是中近景 + 斜角。
CAMERA_PRESETS: list[dict[str, str]] = [
    {"key": "front_medium", "label": "正面中景", "shot_size": "中景", "camera_view": "正面0°", "camera_move": "固定"},
    {"key": "front_close", "label": "正面特写", "shot_size": "特写", "camera_view": "正面0°", "camera_move": "固定"},
    {"key": "front_wide", "label": "正面全景", "shot_size": "全景", "camera_view": "正面0°", "camera_move": "固定"},
    {"key": "side_follow", "label": "侧面跟拍", "shot_size": "中近景", "camera_view": "斜角30-60°", "camera_move": "跟拍跟镜"},
    {"key": "side_close", "label": "侧面近景", "shot_size": "近景", "camera_view": "侧面90°", "camera_move": "固定"},
    {"key": "over_shoulder", "label": "过肩镜头", "shot_size": "中近景", "camera_view": "过肩", "camera_move": "固定"},
    {"key": "high45", "label": "45°俯拍", "shot_size": "中景", "camera_view": "俯拍", "camera_move": "固定"},
    {"key": "low_angle", "label": "低角度仰拍", "shot_size": "中近景", "camera_view": "仰拍", "camera_move": "急速推镜"},
    {"key": "bird_eye", "label": "鸟瞰全景", "shot_size": "极宏观大远景EWS", "camera_view": "鸟瞰", "camera_move": "固定"},
    {"key": "reverse_shot", "label": "过肩反打", "shot_size": "近景", "camera_view": "过肩", "camera_move": "甩镜闪切"},
    {"key": "emotion_close", "label": "情绪特写", "shot_size": "特写", "camera_view": "斜角30-60°", "camera_move": "急速推镜"},
    {"key": "macro", "label": "极微距细节", "shot_size": "极微距特写ECU", "camera_view": "斜角30-60°", "camera_move": "固定"},
    {"key": "hit_stop", "label": "命中定格", "shot_size": "近景", "camera_view": "斜角30-60°", "camera_move": "命中定格HitStop"},
]

_VIDEO_MODELS = {"MiniMax-H3", "minimax-h3-lite"}
_IMAGE_MODELS = {
    "gpt-image-2",
    "gpt-image-2-2K",
    "gpt-image-2-4K",
    "gpt-image-2.5",
    "gpt-image-2.5-flare",
    "gpt-image-2.5-sunburst",
    "mock-image-1",
}


def _uid(prefix: str = "n") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _as_float(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _as_int(v: Any, default: int = 0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def parse_model_field(raw: Any) -> dict[str, str]:
    """ToonFlow 的 model 是字符串化 JSON：`"[\\"apiMart\\",\\"seedance-2.5\\"]"`。

    也兼容普通字符串 `"MiniMax-H3"` 与数组 `["compshare","MiniMax-H3"]`。
    """
    val: Any = raw
    for _ in range(2):  # 可能被字符串化两层
        if isinstance(val, str):
            s = val.strip()
            if s.startswith("[") or s.startswith('"'):
                try:
                    val = json.loads(s)
                    continue
                except json.JSONDecodeError:
                    pass
            return {"provider": "", "model": s}
        break

    if isinstance(val, list):
        parts = [str(x) for x in val if x is not None]
        if len(parts) >= 2:
            return {"provider": parts[0], "model": parts[1]}
        if parts:
            return {"provider": "", "model": parts[0]}
    if isinstance(val, dict):
        return {
            "provider": str(val.get("provider") or ""),
            "model": str(val.get("model") or val.get("name") or ""),
        }
    return {"provider": "", "model": ""}


def _default_data(kind: str) -> dict[str, Any]:
    if kind == "text":
        return {"title": "文本", "content": "", "source": "manual"}
    if kind == "asset":
        return {"asset_id": None, "name": "", "anchor_code": "", "media_kind": "image"}
    if kind == "image":
        return {
            "prompt": "",
            "model": "gpt-image-2",
            "aspect_ratio": "9:16",
            "asset_id": None,
            "task_id": None,
            "status": "idle",
            "error": None,
        }
    if kind == "video":
        return {
            "prompt": "",
            "model": "MiniMax-H3",
            "provider": "compshare",
            "resolution": "768P",
            "ratio": "9:16",
            "duration": 5,
            "segment_id": None,
            "first_frame_asset_id": None,
            "mute_audio": False,
            "asset_id": None,
            "task_id": None,
            "status": "idle",
            "error": None,
        }
    if kind == "compose":
        return {"clips": [], "bgm_asset_id": None, "asset_id": None, "status": "idle"}
    if kind == "agent":
        return {"prompt": "", "output": "", "status": "idle"}
    return {}


def normalize_node(raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """把任意来源的节点规范成统一结构。返回 (节点, 问题列表)。"""
    issues: list[str] = []
    kind = str(raw.get("kind") or raw.get("type") or "").strip()
    original_type = kind

    if kind not in NODE_SPECS or kind == "unknown":
        kind = "unknown"
        issues.append(f"节点类型 `{original_type}` 未识别，已保留占位")

    data = dict(raw.get("data") or {})
    # 上次规范化留下的问题标记不继承 —— 问题要按当前内容重新算，
    # 否则用户改好模型后旧警告还挂着，越保存越多
    data.pop("_issues", None)
    base = _default_data(kind)
    for k, v in base.items():
        data.setdefault(k, v)

    # 视频节点的枚举兜底
    if kind == "video":
        res = str(data.get("resolution") or "768P").upper()
        if res not in VIDEO_RESOLUTIONS:
            # 720p / 512p 这类不在 H3 支持列表
            fallback = {"720P": "768P", "512P": "480P", "2K": "2K", "4K": "4K"}.get(res)
            if fallback:
                issues.append(f"分辨率 {res} 不支持，已改为 {fallback}")
                res = fallback
            else:
                issues.append(f"分辨率 {res} 不支持，已回落到 768P")
                res = "768P"
        data["resolution"] = res

        ratio = str(data.get("ratio") or "9:16")
        if ratio not in VIDEO_RATIOS:
            issues.append(f"画幅 {ratio} 不支持，已回落到 9:16")
            ratio = "9:16"
        data["ratio"] = ratio

        duration = _as_int(data.get("duration"), 5)
        if duration not in VIDEO_DURATIONS:
            corrected = min(VIDEO_DURATIONS, key=lambda value: (abs(value - duration), value))
            issues.append(
                f"H3 不支持 {duration}s，已改为最接近的 {corrected}s；单段最大 15s"
            )
            duration = corrected
        data["duration"] = duration

        model = str(data.get("model") or "MiniMax-H3")
        if model not in _VIDEO_MODELS:
            issues.append(f"视频模型 `{model}` 平台未接入，需改成 MiniMax-H3 才能生成")
        data["model"] = model

    if kind == "image":
        model = str(data.get("model") or "gpt-image-2")
        if model not in _IMAGE_MODELS:
            issues.append(f"图片模型 `{model}` 未接入，已回落到 gpt-image-2")
            model = "gpt-image-2"
        data["model"] = model

    node = {
        "id": str(raw.get("id") or _uid()),
        "kind": kind,
        "position": {
            "x": round(_as_float((raw.get("position") or {}).get("x")), 2),
            "y": round(_as_float((raw.get("position") or {}).get("y")), 2),
        },
        "data": data,
    }
    if kind == "unknown":
        node["data"]["original_type"] = original_type
        node["data"]["original_data"] = (raw.get("data") or {})
    # 保留原始尺寸提示（ToonFlow 没有这字段，但从别的来源导入可能有）
    if raw.get("width") or raw.get("height"):
        node["size"] = {
            "width": _as_int(raw.get("width"), 0) or None,
            "height": _as_int(raw.get("height"), 0) or None,
        }
    return node, issues


def node_data_types(node: dict[str, Any]) -> tuple[list[str], list[str]]:
    spec = NODE_SPECS.get(node.get("kind") or "unknown") or NODE_SPECS["unknown"]
    outs = list(spec["outputs"])
    # 资产节点按实际媒体类型收窄输出
    if node.get("kind") == "asset":
        mk = str((node.get("data") or {}).get("media_kind") or "image").upper()
        outs = [mk] if mk in DATA_TYPES else ["FILE"]
    return list(spec["inputs"]), outs


def normalize_edge(
    raw: dict[str, Any], nodes: dict[str, dict[str, Any]]
) -> tuple[dict[str, Any] | None, list[str]]:
    """校验并规范化一条连线。返回 (edge 或 None, 问题列表)。"""
    issues: list[str] = []
    src = str(raw.get("source") or "")
    dst = str(raw.get("target") or "")
    if src not in nodes or dst not in nodes:
        return None, ["连线指向不存在的节点，已丢弃"]

    src_inputs, src_outputs = node_data_types(nodes[src])
    dst_inputs, _ = node_data_types(nodes[dst])

    # 有声明 handle 类型就用它，否则认为输出/输入的第一种类型
    src_type = str((raw.get("data") or {}).get("source_type") or "").upper()
    if src_type not in DATA_TYPES:
        src_type = src_outputs[0] if src_outputs else "FILE"

    if dst_inputs and src_type not in dst_inputs:
        # 不兼容也保留，但标出来 —— 用户可能只是还没改完节点类型
        issues.append(
            f"{src} → {dst} 类型不匹配：{src_type} 不能接到 {dst_inputs}"
        )

    edge = {
        "id": str(raw.get("id") or f"e_{uuid.uuid4().hex[:12]}"),
        "source": src,
        "target": dst,
        "sourceHandle": raw.get("sourceHandle") or "out",
        "targetHandle": raw.get("targetHandle") or "in",
        "data": {"source_type": src_type, **({"issues": issues} if issues else {})},
    }
    return edge, issues


def normalize_doc(
    raw: Any,
    *,
    default_viewport: dict[str, float] | None = None,
    strict: bool = False,
) -> tuple[dict, list[str]]:
    """任意画布文档 → 规范文档 + 问题清单。

    `strict=True` 时，结构不对**直接报错**而不是兜成空文档。
    保存路径必须用 strict —— 否则前端传错格式会把整张画布静默清空。
    """
    issues: list[str] = []
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("画布文档必须是 JSON 对象")
        return blank_doc(default_viewport), ["文档不是对象，已新建空白画布"]

    raw_nodes = raw.get("nodes") or []
    raw_edges = raw.get("edges") or []
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        if strict:
            raise ValueError("nodes 与 edges 必须是数组")
        return blank_doc(default_viewport), ["nodes/edges 不是数组，已新建空白画布"]

    if strict:
        bad = [i for i, n in enumerate(raw_nodes) if not isinstance(n, dict)]
        if bad:
            raise ValueError(f"nodes[{bad[0]}] 不是对象")
        bad_e = [i for i, e in enumerate(raw_edges) if not isinstance(e, dict)]
        if bad_e:
            raise ValueError(f"edges[{bad_e[0]}] 不是对象")

    nodes: list[dict[str, Any]] = []
    for rn in raw_nodes:
        if not isinstance(rn, dict):
            continue
        node, node_issues = normalize_node(rn)
        if node["data"].get("_issues"):
            node_issues += node["data"].pop("_issues")
        if node_issues:
            node["data"]["_issues"] = node_issues
            issues += [f"{node['id'][:8]}: {x}" for x in node_issues]
        nodes.append(node)

    by_id = {n["id"]: n for n in nodes}

    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for re_ in raw_edges:
        if not isinstance(re_, dict):
            continue
        edge, edge_issues = normalize_edge(re_, by_id)
        if edge is None:
            issues += edge_issues
            continue
        key = (edge["source"], edge["target"], edge["sourceHandle"])
        if key in seen:
            issues.append("重复连线已丢弃")
            continue
        seen.add(key)
        edges.append(edge)
        if edge_issues:
            issues += edge_issues

    vp = raw.get("viewport") or {}
    viewport = {
        "x": round(_as_float(vp.get("x"), 0), 2),
        "y": round(_as_float(vp.get("y"), 0), 2),
        "zoom": round(min(2.5, max(0.15, _as_float(vp.get("zoom"), 1))), 3),
    } or dict(default_viewport or {"x": 0, "y": 0, "zoom": 1})

    return {
        "schema_version": SCHEMA_VERSION,
        "nodes": nodes,
        "edges": edges,
        "viewport": viewport,
    }, issues


def blank_doc(viewport: dict[str, float] | None = None) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "nodes": [],
        "edges": [],
        "viewport": dict(viewport or {"x": 0, "y": 0, "zoom": 1}),
    }


def make_node(kind: str, *, position: dict[str, float], data: dict[str, Any] | None = None) -> dict:
    node, _ = normalize_node(
        {"id": _uid(), "kind": kind, "position": position, "data": data or {}}
    )
    return node


# ---------------- ToonFlow 导入 ----------------


def _toonflow_kind(node_type: str) -> str:
    t = node_type.lower()
    if "textnode" in t:
        return "text"
    if "videogeneration" in t or "videonode" in t:
        return "video"
    if "imagegeneration" in t or "imagenode" in t:
        return "image"
    if "audionode" in t or "audiogeneration" in t:
        return "asset"
    return "unknown"


def import_toonflow(raw: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """把 ToonFlow / Vue-Flow 风格工程转成本平台文档。

    返回 (doc, report)。report 里记清楚的映射与告警，导入后前端直接展示。
    """
    report: dict[str, Any] = {
        "source": "toonflow",
        "nodes_in": 0,
        "nodes_out": 0,
        "edges_in": 0,
        "edges_out": 0,
        "kinds": {},
        "warnings": [],
    }
    if not isinstance(raw, dict):
        return blank_doc(), {**report, "warnings": ["文件不是合法的 JSON 对象"]}
    if raw.get("toonflowCanvas") is not True and "nodes" not in raw:
        report["warnings"].append("没有 toonflowCanvas 标记，按通用画布格式尝试解析")

    nodes: list[dict[str, Any]] = []
    raw_nodes = raw.get("nodes") or []
    report["nodes_in"] = len(raw_nodes)

    for rn in raw_nodes:
        if not isinstance(rn, dict):
            continue
        src_type = str(rn.get("type") or "")
        kind = _toonflow_kind(src_type)
        data_in = rn.get("data") or {}

        mapped: dict[str, Any] = {}
        if kind == "text":
            mapped = {
                "title": str(data_in.get("label") or "文本")[:120],
                "content": "",
                "source": "manual",
            }
            # textPath 指向的正文在 ToonFlow 的 assets 目录里，这边拿不到
            if data_in.get("textPath"):
                mapped["toonflow_text_path"] = str(data_in["textPath"])
                report["warnings"].append(
                    f"文本节点「{mapped['title']}」的正文在对方 assets 目录，需手动补"
                )
        elif kind == "video":
            model = parse_model_field(data_in.get("model"))
            mute = not bool(data_in.get("generateAudio", True))
            mapped = {
                "prompt": str(data_in.get("prompt") or ""),
                "model": model["model"] or "MiniMax-H3",
                "provider": model["provider"] or "compshare",
                "resolution": str(data_in.get("resolution") or "768P"),
                "ratio": str(data_in.get("ratio") or "9:16"),
                "duration": _as_int(data_in.get("duration"), 5),
                "mute_audio": mute,
            }
            if model["model"] and model["model"] not in _VIDEO_MODELS:
                report["warnings"].append(
                    f"视频模型 `{model['provider']}/{model['model']}` 未接入，节点已保留，"
                    "生成前需切到 MiniMax-H3"
                )
        elif kind == "image":
            model = parse_model_field(data_in.get("model"))
            mapped = {
                "prompt": str(data_in.get("prompt") or ""),
                "model": model["model"] or "gpt-image-2",
                "aspect_ratio": str(data_in.get("ratio") or "9:16"),
            }
        elif kind == "unknown":
            mapped = {"original_type": src_type, "original_data": data_in}
            report["warnings"].append(f"节点 `{src_type}` 未识别，已保留占位")

        node, node_issues = normalize_node(
            {
                "id": str(rn.get("id") or _uid()),
                "kind": kind,
                "position": rn.get("position") or {},
                "data": mapped,
                "width": rn.get("width"),
                "height": rn.get("height"),
            }
        )
        if node_issues:
            node["data"]["_issues"] = node_issues
            report["warnings"] += node_issues
        nodes.append(node)
        report["kinds"][kind] = report["kinds"].get(kind, 0) + 1

    by_id = {n["id"]: n for n in nodes}

    edges: list[dict[str, Any]] = []
    raw_edges = raw.get("edges") or []
    report["edges_in"] = len(raw_edges)
    for re_ in raw_edges:
        if not isinstance(re_, dict):
            continue
        # ToonFlow 的 dataType 在节点 handles 里，这里从 source 节点推断
        src = by_id.get(str(re_.get("source") or ""))
        src_type = ""
        if src is not None:
            _, outs = node_data_types(src)
            src_type = outs[0] if outs else ""
        edge, edge_issues = normalize_edge(
            {
                "id": re_.get("id"),
                "source": re_.get("source"),
                "target": re_.get("target"),
                "sourceHandle": re_.get("sourceHandle"),
                "targetHandle": re_.get("targetHandle"),
                "data": {"source_type": src_type},
            },
            by_id,
        )
        if edge is None:
            report["warnings"] += edge_issues
            continue
        edges.append(edge)
        if edge_issues:
            report["warnings"] += edge_issues

    vp = raw.get("viewport") or {}
    doc = {
        "schema_version": SCHEMA_VERSION,
        "nodes": nodes,
        "edges": edges,
        "viewport": {
            "x": round(_as_float(vp.get("x")), 2),
            "y": round(_as_float(vp.get("y")), 2),
            "zoom": round(min(2.5, max(0.15, _as_float(vp.get("zoom"), 1))), 3),
        },
    }
    report["nodes_out"] = len(nodes)
    report["edges_out"] = len(edges)
    # 去重但保序
    report["warnings"] = list(dict.fromkeys(report["warnings"]))
    return doc, report


# ---------------- 节点估价 ----------------


def estimate_node(node: dict[str, Any], prices: dict[str, int]) -> dict[str, Any]:
    """给前端算一个"这点下去要花多少"。价格从 price_rule 来，不写死。"""
    kind = node.get("kind")
    data = node.get("data") or {}
    if kind == "image":
        model = str(data.get("model") or "gpt-image-2")
        tier = "4K" if model.endswith("4K") else ("2K" if model.endswith("2K") else "1K")
        return {"points": prices.get(f"image:{model}:{tier}", 0), "unit": "image"}
    if kind == "video":
        res = str(data.get("resolution") or "768P")
        duration = _as_int(data.get("duration"), 5)
        per = prices.get(f"video:{res}", 0)
        return {"points": per * duration, "unit": "second", "per_second": per, "seconds": duration}
    return {"points": 0, "unit": "none"}
