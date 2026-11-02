"""MiniMax H3 原生提示词适配与门禁。

上游仍保存老李七段式中间稿；本服务在视频提交前按实际输入模式转换为
Ref2VA 六段式或 I2VA/FL2VA/L2VA 三字段，并执行 H1~H15 的关键门禁。
"""

from __future__ import annotations

import asyncio
import ast
import hashlib
import json
import re
from functools import lru_cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.domain import bg_anchors as bg_anchors_mod
from app.domain import catalog
from app.domain.models.asset import Asset
from app.domain.models.script import ScriptEpisode, ScriptScene
from app.domain.models.storyboard import StoryboardSegment
from app.domain.services import asset_service
from app.errors import AppError, NotFound, ValidationError

REF_FIELDS = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)
BASE_FIELDS = (
    "integrated_multimodal_description",
    "overall_soundscape",
    "non_diegetic_music",
)
LEGAL_RETENTION = (
    "fully_preserved",
    "partially_preserved",
    "attribute_transfer",
    "weak_reference",
    "fully_copy",
    "partially_copy",
    "reference",
)
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_TIMECODE_RE = re.compile(r"At\s+00:(\d{2})\.(\d{3})", re.I)
_NEGATIVE_RE = re.compile(
    r"(?:\b(?:do not|don't|without|avoid|forbid(?:den)?|no)\b|不要|禁止|没有|不得)",
    re.I,
)
_WORKFLOW_LEAK_RE = re.compile(
    r"\b(?:Ref2VA|I2VA|FL2VA|L2VA|feed(?:ing)?|slot-compressed|reference slots?|24\s*FPS)\b|"
    r"(?:21:9|16:9|9:16|4:3|3:4|1:1)\s*(?:vertical|horizontal|aspect|composition)?",
    re.I,
)
_STORYBOARD_REFERENCE_BLACKOUT_RE = re.compile(
    r"全黑|纯黑|黑场|黑暗吞没|吞没一切|(?:full|solid|pure)\s+black|black(?:out|\s+screen)",
    re.I,
)

_COMPILE_LOCKS: dict[str, asyncio.Lock] = {}
H3_COMPILE_TIMEOUT_S = 90
H3_COMPILE_MAX_TOKENS = 2600
H3_COMPILER_REVISION = 15

_REF_LABEL_RE = re.compile(r"<(?:Subject|Picture|Video|Audio)\s+\d+>")
_SUMMARY_PREFIX_RE = re.compile(r"^\[reference generation(?:\s*\+[^\]]+)?\]\s*", re.I)

_BLACKOUT_RE = re.compile(
    r"(?:solid|full|pure)\s+black|black(?:out|\s+screen)|fade(?:s|d)?\s+(?:fully\s+)?to\s+black",
    re.I,
)
_FINAL_BLACKOUT_SECONDS = r"0\.(?:[1-6]\d?|7[0-5]?)"
_FINAL_FRACTION_BLACKOUT_RE = re.compile(
    rf"(?:final|last)\s+{_FINAL_BLACKOUT_SECONDS}\s*(?:seconds?|s)\b.{{0,100}}"
    r"(?:(?:solid|full|pure)\s+black|black(?:out|\s+screen)|fade(?:s|d)?\s+(?:fully\s+)?to\s+black)|"
    r"(?:(?:solid|full|pure)\s+black|black(?:out|\s+screen)|fade(?:s|d)?\s+(?:fully\s+)?to\s+black)"
    rf".{{0,100}}(?:final|last)\s+{_FINAL_BLACKOUT_SECONDS}\s*(?:seconds?|s)\b",
    re.I | re.S,
)
_VISIBLE_AFTER_BLACKOUT_RE = re.compile(
    r"\b(?:dust|silhouette|figure|body|face|hand|ledger|book|light|shadow)\b.{0,80}"
    r"\b(?:appears?|rises?|falls?|moves?|settles?|remains?|visible|seen)\b",
    re.I | re.S,
)


@lru_cache(maxsize=1)
def _h3_skill_contract() -> str:
    """Load the installed Lao Li H3 authority instead of impersonating it in one sentence."""
    path = settings.skills_root / "short-drama-director" / "references" / "h3-adapter.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"缺少漫剧老李 H3 权威规范：{path}") from exc
    start = text.find("## 二、")
    end = text.find("## 五、")
    if start < 0 or end <= start:
        raise RuntimeError("漫剧老李 h3-adapter.md 结构不完整")
    return text[start:end].strip()


def _compile_extra_body(client: Any) -> dict[str, Any] | None:
    """H3 编译只需要结构化正文，Spark 不应消耗时间生成隐藏思考。"""
    model_name = str(getattr(client, "model", "") or "").lower()
    if model_name.startswith("spark-"):
        return {"thinking": {"type": "disabled"}}
    return None


def _panel_coverage(storyboard: dict[str, Any]) -> list[dict[str, Any]]:
    """覆盖表由结构化故事板确定，避免要求模型额外抄写并自证。"""
    return [
        {
            "panel_id": str(panel.get("panel_id") or f"panel-{index}"),
            "shot_no": int(panel.get("shot_no") or index),
        }
        for index, panel in enumerate(storyboard.get("panels") or [], 1)
        if isinstance(panel, dict)
    ]


def _normalize_dialogue_tags(text: str) -> str:
    """模型偶尔保留中文台词却漏写语言标签；这是格式修复，无需再次生成。"""
    def replace(match: re.Match[str]) -> str:
        content = match.group(1).strip()
        if _CJK_RE.search(content) and not content.startswith("[Chinese]"):
            content = f"[Chinese] {content}"
        return f"<d>{content}</d>"

    return re.sub(r"<d>(.*?)</d>", replace, text, flags=re.S | re.I)


def _dialogue_tag_values(text: str) -> list[str]:
    """Return dialogue payloads without H3's language prefix for exact source comparison."""
    values: list[str] = []
    for payload in re.findall(r"<d>(.*?)</d>", text, flags=re.S | re.I):
        value = re.sub(r"^\s*\[Chinese\]\s*", "", payload, flags=re.I).strip()
        if value:
            values.append(value)
    return values


def _ensure_source_dialogues(detail: str, shots: list[dict[str, Any]]) -> str:
    """Restore verbatim source dialogue inside its matching shot block."""
    labels = list(re.finditer(r"\[Shot\s+(\d+)\]", detail, flags=re.I))
    if not labels:
        return detail
    dialogue_by_shot = {
        int(shot.get("shot_no") or 0): str(shot.get("dialogue") or "").strip()
        for shot in shots
        if str(shot.get("dialogue") or "").strip()
    }
    if not dialogue_by_shot:
        return detail

    parts = [detail[: labels[0].start()]]
    for index, label in enumerate(labels):
        end = labels[index + 1].start() if index + 1 < len(labels) else len(detail)
        block = detail[label.start() : end]
        dialogue = dialogue_by_shot.get(int(label.group(1)))
        if dialogue and dialogue not in _dialogue_tag_values(block):
            addition = f" The speaking subject says <d>[Chinese] {dialogue}</d>."
            blackout = _BLACKOUT_RE.search(block)
            if blackout:
                # Keep the restored line before the entire blackout sentence, rather than
                # splicing it between "cuts to" and "solid black". A decimal point in
                # "0.35 seconds" is not a sentence boundary.
                sentence_ends = list(
                    re.finditer(r"[.!?](?=\s+(?:[A-Z<\[]|$))", block[: blackout.start()])
                )
                if sentence_ends:
                    insert_at = sentence_ends[-1].end()
                else:
                    shot_label = re.match(r"\[Shot\s+\d+\]", block, flags=re.I)
                    insert_at = shot_label.end() if shot_label else 0
            else:
                insert_at = len(block.rstrip())
            block = block[:insert_at].rstrip() + addition + " " + block[insert_at:].lstrip()
        parts.append(block)
    return "".join(parts).strip()


def _normalize_non_diegetic_music(value: Any) -> str:
    """H3 requires the music layer even when the segment has no score."""
    text = str(value or "").strip()
    if not text or _NEGATIVE_RE.search(text):
        return "N/A"
    return text


def _normalize_incidental_cjk(text: str) -> str:
    """Remove tiny bilingual leaks while preserving dialogue and quoted scene text."""
    parts = re.split(r'(<d>.*?</d>|"[^"\n]*")', text, flags=re.S | re.I)
    for index in range(0, len(parts), 2):
        parts[index] = re.sub(
            r"\s*[（(][^()（）\n]*[\u3400-\u9fff][^()（）\n]*[)）]",
            "",
            parts[index],
        )
        cjk_count = len(_CJK_RE.findall(parts[index]))
        latin_count = len(re.findall(r"[A-Za-z]", parts[index]))
        if 0 < cjk_count <= 12 and latin_count >= 10:
            parts[index] = re.sub(r"[\u3400-\u9fff]+", "", parts[index])
            parts[index] = re.sub(r"\band\s*,", ",", parts[index], flags=re.I)
            parts[index] = re.sub(r"\s+([,.;:])", r"\1", parts[index])
    return "".join(parts)


def _structured_value(value: Any) -> Any:
    """Recover structured fields from strict JSON or a model's safe Python-literal imitation."""
    if isinstance(value, (dict, list)):
        return value
    text = str(value or "").strip()
    if not text or text[0] not in "[{":
        return value
    for loader in (json.loads, ast.literal_eval):
        try:
            parsed = loader(text)
        except (ValueError, SyntaxError, json.JSONDecodeError):
            continue
        if isinstance(parsed, (dict, list)):
            return parsed
    return value


def _default_subject_definition(item: dict[str, str]) -> str:
    label = item["label"]
    name = item.get("subject_name") or item.get("name") or "the supplied reference"
    role = item.get("role") or "reference"
    if role == "storyboard":
        return (
            f"{label} is the storyboard planning reference for the supplied shots, defining "
            "viewpoint, subject placement, action-phase order, and shot progression."
        )
    if role == "continuity":
        return (
            f"{label} is the previous segment's verified final frame, defining the opening "
            "character positions, facing directions, eyelines, held props, and scene geometry."
        )
    if role == "continuity_video":
        return (
            f"{label} is the previous segment's visual-only continuity reference, defining its final "
            "motion phase, camera side and path, timing, screen direction, and the physical state that "
            "enters the new segment; current source dialogue and assigned audio references define speech."
        )
    if role == "voice":
        speaker = item.get("paired_subject_label") or "the assigned speaking character"
        return (
            f"{label} is {speaker}'s voice reference, defining voiceprint, speaking rate, breath "
            "pattern, articulation, and emotional delivery for this segment's new dialogue."
        )
    if role == "character":
        return f"{label} is {name}, the featured character identity and styling reference."
    if role == "scene":
        return f"{label} is {name}, the environment, spatial layout, material, and lighting reference."
    if role == "prop":
        return f"{label} is {name}, the prop identity, material, wear, and scale reference."
    return f"{label} is {name}, the supplied visual reference."


def _render_subject_definitions(value: Any, manifest: list[dict[str, str]]) -> str:
    """Render one official prose line per input label; the model cannot leak dict syntax."""
    parsed = _structured_value(value)
    definitions: dict[str, str] = {}
    if isinstance(parsed, dict):
        definitions = {str(key): str(val) for key, val in parsed.items()}
    elif isinstance(parsed, list):
        for entry in parsed:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("label") or "").strip()
            definition = str(entry.get("definition") or entry.get("description") or "").strip()
            if label and definition:
                definitions[label] = definition
    else:
        for line in str(parsed or "").splitlines():
            match = _REF_LABEL_RE.search(line)
            if match:
                definitions[match.group(0)] = line[match.end() :].strip(" :-")

    lines: list[str] = []
    for item in manifest:
        label = item["label"]
        if item.get("role") in {"continuity", "continuity_video", "voice"}:
            lines.append(_default_subject_definition(item))
            continue
        definition = definitions.get(label, "").strip()
        definition = re.sub(rf"^{re.escape(label)}\s*(?:is\s+|[:\-]\s*)", "", definition, flags=re.I)
        visual_age = str(item.get("visual_age") or "").strip()
        if visual_age:
            definition = re.sub(
                r"\b(?:(?:about|around|approximately)\s+|~)?\d{1,3}-year-old\b",
                f"{visual_age}-year-old",
                definition,
                count=1,
                flags=re.I,
            )
        lines.append(f"{label} is {definition}" if definition else _default_subject_definition(item))
    return "\n".join(lines)


def _default_retention_line(item: dict[str, str], shot_count: int) -> str:
    label = item["label"]
    scope = ", ".join(f"[Shot {number}]" for number in range(1, shot_count + 1))
    if item.get("role") == "storyboard":
        return (
            f"{label} (guides {scope}): weak_reference - viewpoint, subject placement, "
            "action-phase order, and shot flow guide the target video."
        )
    if item.get("role") == "continuity":
        return (
            f"{label} (controls the entrance of [Shot 1]): partially_preserved - character "
            "positions, facing directions, eyelines, held props, and scene geometry are retained "
            "until the new action visibly changes them."
        )
    if item.get("role") == "continuity_video":
        return (
            f"{label} (controls the entrance of [Shot 1]): partially_preserved - the final motion "
            "phase, camera side and path, timing, screen direction, and physical entrance state are retained."
        )
    if item.get("role") == "voice":
        return (
            f"{label} (applies to spoken dialogue): attribute_transfer - voiceprint, speaking rate, "
            "breath pattern, articulation, and emotional delivery are transferred to the new source dialogue."
        )
    role = item.get("role") or "reference"
    retained = {
        "character": "identity, facial structure, hairstyle, clothing, accessories, and body proportions",
        "scene": "spatial layout, architecture, materials, practical objects, and lighting direction",
        "prop": "shape, material, wear, scale, and identifying details",
    }.get(role, "visible identity and defining attributes")
    return f"{label} (appears in {scope}): fully_preserved - {retained} are retained."


def _render_retention_analysis(value: Any, manifest: list[dict[str, str]], shot_count: int) -> str:
    # Retention describes which reference attributes survive, not what the subject does. Models
    # repeatedly placed transient actions here (for example "holding the ledger in both shots"),
    # which conflicts with the actual state change. Render this section from the real input roles.
    return "\n".join(_default_retention_line(item, shot_count) for item in manifest)


def _normalize_ref_summary(value: Any) -> str:
    text = str(value or "").strip()
    text = re.sub(r"^(?:\[?reference generation\]?\s*[:.\-]?\s*)", "", text, flags=re.I)
    return f"[reference generation] {text}".strip()


def _remove_unsupplied_storyboard_claim(summary: str, manifest: list[dict[str, str]]) -> str:
    if any(item.get("role") == "storyboard" for item in manifest):
        return summary
    value = re.sub(
        r",?\s*(?:while|and)\s+(?:the\s+)?(?:upstream\s+)?storyboard\s+(?:sheet|image|board)s?\b[^.;]*(?=[.;])",
        "",
        summary,
        flags=re.I,
    )
    value = re.sub(r"\s+([,.;])", r"\1", value)
    return value


def _ensure_voice_summary_labels(summary: str, manifest: list[dict[str, str]]) -> str:
    value = summary.rstrip()
    for item in manifest:
        label = item.get("label") or ""
        if item.get("role") != "voice" or not label or label in value:
            continue
        speaker = item.get("paired_subject_label") or "the assigned speaking character"
        value += f" {label} supplies {speaker}'s voiceprint and delivery for the new dialogue."
    return value


def _bind_storyboard_references(detail: str, manifest: list[dict[str, str]]) -> str:
    """Bind planning and continuity pictures in the Ref2VA style opening."""
    missing_storyboards = [
        item["label"]
        for item in manifest
        if item.get("role") == "storyboard" and item["label"] not in detail
    ]
    missing_continuity = [
        item["label"]
        for item in manifest
        if item.get("role") == "continuity" and item["label"] not in detail
    ]
    missing_continuity_videos = [
        item["label"]
        for item in manifest
        if item.get("role") == "continuity_video" and item["label"] not in detail
    ]
    missing_voices = [
        item
        for item in manifest
        if item.get("role") == "voice" and item["label"] not in detail
    ]
    if (
        not missing_storyboards
        and not missing_continuity
        and not missing_continuity_videos
        and not missing_voices
    ):
        return detail
    bindings: list[str] = []
    if missing_continuity:
        bindings.append(
            "The opening composition uses "
            + ", ".join(missing_continuity)
            + " to retain character positions, facing directions, eyelines, held props, and scene geometry."
        )
    if missing_continuity_videos:
        bindings.append(
            "The entrance motion, camera side and path, timing, and screen direction continue from "
            + ", ".join(missing_continuity_videos)
            + "; its final state enters the first shot, while the new segment advances into the next action."
        )
    for item in missing_voices:
        speaker = item.get("paired_subject_label") or "the assigned speaking character"
        bindings.append(
            f"{speaker}'s new source dialogue uses {item['label']} for voiceprint, speaking rate, "
            "breath pattern, articulation, and emotional delivery."
        )
    if missing_storyboards:
        bindings.append(
            "Shot progression uses "
            + ", ".join(missing_storyboards)
            + " as weak storyboard guidance for viewpoint, subject placement, action-phase order, and shot flow."
        )
    binding = " ".join(bindings) + " "
    shot_start = detail.find("[Shot 1]")
    if shot_start < 0:
        return binding + detail
    return detail[:shot_start] + binding + detail[shot_start:]


def _clean_workflow_language(text: str) -> str:
    """Keep reference purpose while removing platform instructions from the render prompt."""
    value = re.sub(
        r";?\s*for\s+Ref2VA,?\s+feed\b[^.;]*(?:[.;]|$)",
        ".",
        text,
        flags=re.I,
    )
    value = re.sub(r"\b(?:asset|character) plate\b", "character reference", value, flags=re.I)
    value = re.sub(r"\b(?:nine-grid )?scene plate\b", "scene reference", value, flags=re.I)
    value = re.sub(r"\bslot-compressed\b", "multi-view", value, flags=re.I)
    value = re.sub(r"\b24\s*FPS\b\s*(?:with\s*)?", "", value, flags=re.I)
    value = re.sub(
        r"\b(?:21:9|16:9|9:16|4:3|3:4|1:1)\s*(?:vertical|horizontal)?\s*(?:aspect|composition)?\s*,?\s*",
        "",
        value,
        flags=re.I,
    )
    value = re.sub(r"\s+with no visible event after full black", "", value, flags=re.I)
    # The render prompt states what is visible/audible. Drop residual negative clauses copied
    # from an asset-sheet instruction instead of forwarding their forbidden concept roots.
    value = re.sub(
        r"(?:,?\s+|^)(?:with\s+)?no\s+[^.;:\n]+[.;]?",
        "",
        value,
        flags=re.I,
    )
    value = re.sub(
        r"(?:,?\s+|^)(?:without|do not|don't|avoid|forbid(?:den)?)\s+[^.;:\n]+[.;]?",
        "",
        value,
        flags=re.I,
    )
    value = re.sub(r"\s{2,}", " ", value)
    return value.strip()


def _visual_source_excerpt(value: Any, limit: int = 1800) -> str:
    """Give the compiler visual facts from asset prompts, excluding image-sheet prohibitions."""
    text = str(value or "")
    text = re.sub(r"\([^)]*\bno\b[^)]*\)", "", text, flags=re.I)
    text = re.sub(r"(?:禁止|不得|不要)[^。\n]*", "", text)
    text = re.sub(r"不(?:携带|手持|放置|裁|截断|露底|重复|出现|设置)[^。；;\n]*", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _dedupe_shot_labels(detail: str) -> str:
    """A timing change inside one shot is not a new shot and must not repeat the label."""
    seen: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        label = match.group(0)
        if label in seen:
            return ""
        seen.add(label)
        return label

    return re.sub(r"\[Shot\s+\d+\]", replace, detail)


def _json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("H3 转换结果没有 JSON 对象")
    # Spark 偶尔在 JSON 字符串内直接输出换行；strict=False 仅放宽控制字符解析，
    # 字段、时码、语言和内容仍由后续 H1~H12 门禁完整检查。
    value = json.loads(text[start : end + 1], strict=False)
    if not isinstance(value, dict):
        raise ValueError("H3 转换结果顶层必须是对象")
    return value


def mode_from_inputs(*, first_frame: str | None, last_frame: str | None, reference_ids: list[str]) -> str:
    if reference_ids:
        return "refs"
    if first_frame and last_frame:
        return "first_last"
    if first_frame:
        return "first"
    if last_frame:
        return "last"
    return "text"


def _shot_timeline(shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn planned shot durations into the only legal H3 cut timeline."""
    elapsed = 0.0
    timeline: list[dict[str, Any]] = []
    for shot in shots:
        duration = round(float(shot.get("duration_s") or 0), 3)
        start = round(elapsed, 3)
        elapsed = round(elapsed + duration, 3)
        timeline.append(
            {
                "shot_no": int(shot.get("shot_no") or len(timeline) + 1),
                "start_seconds": start,
                "end_seconds": elapsed,
                "duration_seconds": duration,
            }
        )
    return timeline


_STATE_CONFLICT_DIMENSIONS: tuple[tuple[str, tuple[tuple[str, re.Pattern[str]], ...]], ...] = (
    (
        "人物姿态",
        (
            ("站立", re.compile(r"站立|站着|站在|站起|起身|直立")),
            ("坐姿", re.compile(r"坐着|坐在|坐下|坐起|落座")),
            ("躺倒", re.compile(r"仰躺|躺着|躺在|倒地|倒在|贴地")),
            ("跪姿", re.compile(r"跪下|跪在|半跪|双膝着地")),
        ),
    ),
    (
        "垂直动作",
        (
            ("下坠", re.compile(r"下坠|坠落|坠下|向下掉|往下落|自由落体")),
            ("上升", re.compile(r"上升|升起|向上移|往上升")),
        ),
    ),
    (
        "屏幕方向",
        (
            ("向左", re.compile(r"向左|往左|画面左侧|左移")),
            ("向右", re.compile(r"向右|往右|画面右侧|右移")),
        ),
    ),
)


def _state_conflicts(previous_state: str, current_state: str) -> list[str]:
    """Report only explicit physical contradictions, not harmless wording changes.

    The two state descriptions describe different sides of one cut and are therefore expected to
    use different sentences. A mismatch is actionable only when both sides declare incompatible
    values for the same physical dimension.
    """
    conflicts: list[str] = []
    for dimension, values in _STATE_CONFLICT_DIMENSIONS:
        previous_value = next((label for label, pattern in values if pattern.search(previous_state)), None)
        current_value = next((label for label, pattern in values if pattern.search(current_state)), None)
        if previous_value and current_value and previous_value != current_value:
            conflicts.append(f"{dimension}冲突：上一镜为“{previous_value}”，下一镜起始为“{current_value}”")
    return conflicts


def _shot_linkage_report(shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Preflight each editorial cut using Lao Li's five continuity dimensions.

    Axis/eyeline/hand/prop detail can only be fully verified when the authored state fields carry it.
    Missing evidence is therefore reported instead of being silently treated as a pass.
    """
    timeline = _shot_timeline(shots)
    pairs: list[dict[str, Any]] = []
    for index in range(1, len(shots)):
        previous = shots[index - 1]
        current = shots[index]
        previous_state = str(previous.get("state_after") or "").strip()
        current_state = str(current.get("state_before") or "").strip()
        issues: list[dict[str, str]] = []
        if not previous_state or not current_state:
            issues.append(
                {
                    "dimension": "state",
                    "severity": "warn",
                    "message": "缺少上一镜终态或下一镜起态，无法核对站位、视线、手位和道具状态",
                }
            )
        else:
            issues.extend(
                {
                    "dimension": "state",
                    "severity": "warn",
                    "message": message,
                }
                for message in _state_conflicts(previous_state, current_state)
            )

        same_size = str(previous.get("shot_size") or "") == str(current.get("shot_size") or "")
        same_view = str(previous.get("camera_view") or "") == str(current.get("camera_view") or "")
        if same_size and same_view:
            issues.append(
                {
                    "dimension": "camera",
                    "severity": "warn",
                    "message": "相邻镜头景别和机位相同，存在无变化硬切风险",
                }
            )

        pairs.append(
            {
                "from_shot": int(previous.get("shot_no") or index),
                "to_shot": int(current.get("shot_no") or index + 1),
                "cut_at_seconds": timeline[index]["start_seconds"],
                "from_state": previous_state,
                "to_state": current_state,
                "status": "warn" if issues else "ok",
                "issues": issues,
                "checks": ["动作相位", "站位与轴线", "视线", "手位与道具", "景别与机位"],
            }
        )
    return pairs


def _ensure_shot_handoffs(detail: str, shot_count: int) -> str:
    """Make every later H3 shot explicitly enter from the preceding visible end state."""
    handoff = (
        "The opening action carries forward the preceding shot's final body pose, gaze, "
        "hand-and-prop state, screen direction, and unfinished motion before the new beat develops."
    )
    output = detail
    for shot_no in range(2, shot_count + 1):
        label = f"[Shot {shot_no}]"
        start = output.find(label)
        if start < 0:
            continue
        end = output.find(f"[Shot {shot_no + 1}]", start) if shot_no < shot_count else len(output)
        block = output[start:end]
        if re.search(r"\b(?:carries forward|continues from|preserves the preceding|maintains the preceding)\b", block, re.I):
            continue
        sentence_end = block.find(". ")
        insert_at = start + sentence_end + 2 if sentence_end >= 0 else start + len(label)
        prefix = output[:insert_at]
        separator = "" if not prefix or prefix[-1].isspace() else " "
        output = prefix + separator + handoff + " " + output[insert_at:]
    return re.sub(r"\s+", " ", output).strip()


def _validate_shot_plan(detail: str, shots: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Validate that H3 preserved shot count and exact authored cut points."""
    issues: list[dict[str, str]] = []
    expected_labels = [int(shot.get("shot_no") or index + 1) for index, shot in enumerate(shots)]
    actual_labels = [int(value) for value in re.findall(r"\[Shot\s+(\d+)\]", detail)]
    if actual_labels != expected_labels:
        issues.append(
            {
                "rule": "H15",
                "severity": "fail",
                "message": f"H3 镜头数或顺序与分镜不一致：期望 {expected_labels}，实际 {actual_labels}",
            }
        )
    expected_cuts = [item["start_seconds"] for item in _shot_timeline(shots)[1:]]
    actual_cuts = [round(int(sec) + int(ms) / 1000, 3) for sec, ms in _TIMECODE_RE.findall(detail)]
    if actual_cuts != expected_cuts:
        issues.append(
            {
                "rule": "H15",
                "severity": "fail",
                "message": f"H3 切点未按分镜时长落地：期望 {expected_cuts}，实际 {actual_cuts}",
            }
        )
    return issues


def _strip_allowed_cjk(text: str) -> str:
    # 中文只允许出现在对白标签或双引号内的画内文字。
    text = re.sub(r"<d>.*?</d>", "", text, flags=re.S | re.I)
    text = re.sub(r'"[^"\n]*"', "", text)
    return text


def validate_fields(fields: dict[str, Any], *, mode: str, duration: int) -> list[dict[str, str]]:
    required = REF_FIELDS if mode == "refs" else BASE_FIELDS
    issues: list[dict[str, str]] = []
    for key in required:
        if not str(fields.get(key) or "").strip():
            issues.append({"rule": "H1", "severity": "fail", "message": f"缺少 H3 字段 {key}"})
    extras = [key for key in fields if key not in {*required, "instruction"}]
    if extras:
        issues.append({"rule": "H1", "severity": "fail", "message": f"出现非 H3 字段：{extras}"})

    body = "\n".join(str(fields.get(key) or "") for key in required)
    if _CJK_RE.search(_strip_allowed_cjk(body)):
        issues.append({"rule": "H4", "severity": "fail", "message": "H3 正文含未包入 <d> 或双引号的中文"})
    if "@CHR-" in body or "@SCN-" in body or "@PRP-" in body or "【" in body:
        issues.append({"rule": "H2", "severity": "fail", "message": "H3 正文残留七段式栏名或 @ 锚点"})
    if _NEGATIVE_RE.search(body):
        issues.append({"rule": "H8", "severity": "fail", "message": "H3 正文含否定式指导，应改写为正向可见内容"})
    if _WORKFLOW_LEAK_RE.search(body):
        issues.append({"rule": "H8", "severity": "fail", "message": "H3 正文泄漏输入模式、投喂操作或载荷参数"})

    detail_key = "detailed_description" if mode == "refs" else "integrated_multimodal_description"
    detail = str(fields.get(detail_key) or "")
    if "[Shot 1]" not in detail:
        issues.append({"rule": "H12", "severity": "fail", "message": "首镜缺少 [Shot 1] 具名主体锚定"})
    shot_labels = [int(value) for value in re.findall(r"\[Shot\s+(\d+)\]", detail)]
    if len(shot_labels) != len(set(shot_labels)) or (
        shot_labels and sorted(shot_labels) != list(range(1, max(shot_labels) + 1))
    ):
        issues.append({"rule": "H2", "severity": "fail", "message": "[Shot N] 镜号重复或不连续"})
    times = [int(sec) + int(ms) / 1000 for sec, ms in _TIMECODE_RE.findall(detail)]
    if any(value > duration for value in times) or times != sorted(times):
        issues.append({"rule": "H2", "severity": "fail", "message": "镜头时间码未递增或超过段时长"})

    blackout = _BLACKOUT_RE.search(detail)
    if blackout:
        blackout_times = [
            int(sec) + int(ms) / 1000
            for sec, ms in _TIMECODE_RE.findall(detail[: blackout.start()])
        ]
        blackout_start = blackout_times[-1] if blackout_times else 0.0
        # The final-fraction qualifier often appears at the start of a detailed shot sentence,
        # several hundred characters before its closing "cut to black" phrase.
        context_start = max(0, blackout.start() - 420)
        context_end = min(len(detail), blackout.end() + 420)
        has_final_fraction = bool(
            _FINAL_FRACTION_BLACKOUT_RE.search(detail[context_start:context_end])
        )
        if not has_final_fraction and blackout_start < max(0.0, duration - 0.75):
            issues.append(
                {
                    "rule": "H13",
                    "severity": "fail",
                    "message": "纯黑画面出现过早；黑场只能落在结尾最后 0.75 秒内",
                }
            )
        if _VISIBLE_AFTER_BLACKOUT_RE.search(detail[blackout.end() :]):
            issues.append(
                {
                    "rule": "H13",
                    "severity": "fail",
                    "message": "纯黑之后仍描述可见人物或物体，画面指令相互冲突",
                }
            )

    if mode == "refs":
        definitions = str(fields.get("subject_definitions") or "")
        summary = str(fields.get("summary") or "")
        retention = str(fields.get("retention_analysis") or "")
        labels = _REF_LABEL_RE.findall(definitions)
        definition_lines = [line.strip() for line in definitions.splitlines() if line.strip()]
        if not labels or any(
            not _REF_LABEL_RE.match(line) or " is " not in line for line in definition_lines
        ):
            issues.append(
                {
                    "rule": "H5",
                    "severity": "fail",
                    "message": "subject_definitions 必须每行以 <Subject/Picture/Video/Audio N> is 定义一个实际输入",
                }
            )
        if definitions.lstrip().startswith(("{", "[")):
            issues.append({"rule": "H5", "severity": "fail", "message": "subject_definitions 不得使用 JSON/Python 字典样式"})
        if not _SUMMARY_PREFIX_RE.match(summary):
            issues.append({"rule": "H5", "severity": "fail", "message": "summary 必须以 [reference generation] 开头"})
        if not any(token in retention for token in LEGAL_RETENTION):
            issues.append({"rule": "H6", "severity": "fail", "message": "retention_analysis 缺少合法保留度标记"})
        if re.search(r"\(S\d+\)", retention):
            issues.append({"rule": "H6", "severity": "fail", "message": "retention_analysis 不得包含说话人编号"})
        retention_lines = [line.strip() for line in retention.splitlines() if line.strip()]
        for label in dict.fromkeys(labels):
            if label not in summary:
                issues.append({"rule": "H5", "severity": "fail", "message": f"summary 未使用引用标签 {label}"})
            if label not in detail:
                issues.append({"rule": "H5", "severity": "fail", "message": f"镜头正文未绑定引用标签 {label}"})
            matched_lines = [line for line in retention_lines if line.startswith(label)]
            if len(matched_lines) != 1 or not any(token in matched_lines[0] for token in LEGAL_RETENTION):
                issues.append({"rule": "H6", "severity": "fail", "message": f"{label} 必须有且仅有一条合法 retention_analysis"})

        style_opening = detail.split("[Shot 1]", 1)[0].strip()
        if len(style_opening.split()) < 8:
            issues.append({"rule": "H5", "severity": "fail", "message": "Ref2VA detailed_description 必须在 [Shot 1] 前声明画面风格与引用方式"})
        detail_words = len(re.findall(r"\b[\w'-]+\b", _strip_allowed_cjk(detail)))
        detail_min = max(220, round(duration / 15 * 350))
        detail_max = max(420, round(duration / 15 * 500))
        if detail_words < detail_min or detail_words > detail_max:
            issues.append(
                {
                    "rule": "H5",
                    "severity": "fail",
                    "message": f"detailed_description 需 {detail_min}~{detail_max} 个英文词，当前 {detail_words}",
                }
            )

    dialogue_tags = re.findall(r"<d>(.*?)</d>", body, flags=re.S | re.I)
    if any(_CJK_RE.search(item) and not item.strip().startswith("[Chinese]") for item in dialogue_tags):
        issues.append({"rule": "H4", "severity": "fail", "message": "中文对白必须以 <d>[Chinese] 开头"})
    if "台词" in body or "对白" in body:
        issues.append({"rule": "H4", "severity": "fail", "message": "H3 正文残留中文工作流词"})
    return issues


def format_prompt(fields: dict[str, Any], *, mode: str) -> str:
    required = REF_FIELDS if mode == "refs" else BASE_FIELDS
    blocks: list[str] = []
    instruction = str(fields.get("instruction") or "").strip()
    if instruction:
        blocks.extend([instruction, ""])
    for key in required:
        blocks.append(f"{key}:\n{str(fields.get(key) or '').strip()}")
    return "\n\n".join(blocks).strip()


def parse_formatted_prompt(text: str, *, mode: str) -> dict[str, str]:
    required = REF_FIELDS if mode == "refs" else BASE_FIELDS
    positions: list[tuple[int, str]] = []
    for key in required:
        match = re.search(rf"(?m)^{re.escape(key)}:\s*", text)
        if match:
            positions.append((match.start(), key))
    positions.sort()
    fields: dict[str, str] = {}
    for index, (start, key) in enumerate(positions):
        value_start = re.search(rf"(?m)^{re.escape(key)}:\s*", text[start:]).end() + start  # type: ignore[union-attr]
        value_end = positions[index + 1][0] if index + 1 < len(positions) else len(text)
        fields[key] = text[value_start:value_end].strip()
    return fields


def validate_h3_text(text: str, *, mode: str, duration: int) -> list[dict[str, str]]:
    return validate_fields(parse_formatted_prompt(text, mode=mode), mode=mode, duration=duration)


async def _asset_manifest(
    session: AsyncSession,
    project_id: str,
    *,
    mode: str,
    first_frame_asset_id: str | None,
    last_frame_asset_id: str | None,
    reference_asset_ids: list[str],
    reference_video_asset_ids: list[str],
    reference_audio_asset_ids: list[str],
) -> list[dict[str, str]]:
    ids = [
        x
        for x in [
            first_frame_asset_id,
            last_frame_asset_id,
            *reference_asset_ids,
            *reference_video_asset_ids,
            *reference_audio_asset_ids,
        ]
        if x
    ]
    if not ids:
        return []
    rows = list(await session.scalars(select(Asset).where(Asset.id.in_(ids), Asset.project_id == project_id)))
    by_id = {row.id: row for row in rows}
    unconfirmed = [
        row
        for row in rows
        if row.id in reference_asset_ids and not asset_service.is_confirmed_subject_asset(row)
    ]
    if unconfirmed:
        raise ValidationError(
            "存在尚未确认的设定图，不能作为 H3 正式参考",
            code="subject_asset_not_confirmed",
            detail={"asset_ids": [row.id for row in unconfirmed]},
            hint="请先在设定总览中打开图片并点「确认采用」",
        )
    # target_id is the stable subject id generated from kind + name. Resolve it back to a
    # human name so the compiler can map <Subject N> to the correct character/scene/prop.
    from app.domain.services.subject_prompt_service import subject_id

    subject_names: dict[str, str] = {}
    episodes = list(await session.scalars(select(ScriptEpisode).where(ScriptEpisode.project_id == project_id)))
    for episode in episodes:
        for cast in episode.cast_json or []:
            if isinstance(cast, dict) and str(cast.get("name") or "").strip():
                name = str(cast["name"]).strip()
                subject_names[subject_id("character", name)] = name
        for prop in episode.props_json or []:
            if isinstance(prop, dict) and str(prop.get("name") or "").strip():
                name = str(prop["name"]).strip()
                subject_names[subject_id("prop", name)] = name
    scenes = list(
        await session.scalars(
            select(ScriptScene).join(ScriptEpisode).where(ScriptEpisode.project_id == project_id)
        )
    )
    for scene in scenes:
        location = str(scene.asset_location or scene.location or "").strip()
        if location:
            subject_names[subject_id("scene", location)] = location
    output: list[dict[str, str]] = []
    if mode != "refs":
        for number, asset_id in enumerate([x for x in [first_frame_asset_id, last_frame_asset_id] if x], 1):
            asset = by_id.get(str(asset_id))
            output.append({"label": f"<Picture {number}>", "name": asset.name if asset else "keyframe", "use": "first or last frame alignment"})
        return output
    for number, asset_id in enumerate(reference_asset_ids, 1):
        asset = by_id.get(asset_id)
        if asset is None:
            continue
        is_storyboard = asset.target_kind == "storyboard"
        is_continuity = asset.target_kind == "seam"
        raw_source_prompt = str((asset.meta_json or {}).get("prompt") or "")
        age_match = re.search(r"(?:约)?(\d{1,3})岁", raw_source_prompt)
        role = "continuity" if is_continuity else asset.role
        output.append(
            {
                "asset_id": asset.id,
                "target_id": str(asset.target_id or ""),
                "label": f"<Picture {number}>" if is_storyboard or is_continuity else f"<Subject {number}>",
                "name": asset.name or asset.anchor_code or asset.role,
                "role": role,
                "anchor": asset.anchor_code or "",
                "use": (
                    "opening blocking and composition continuity"
                    if is_continuity
                    else "weak_reference for action phases and composition"
                    if is_storyboard
                    else "identity, environment, or prop consistency"
                ),
                "subject_name": subject_names.get(str(asset.target_id or ""), ""),
                "source_description": _visual_source_excerpt(raw_source_prompt),
                "visual_age": age_match.group(1) if age_match and asset.role == "character" else "",
                "video_safe": "false"
                if is_storyboard and _STORYBOARD_REFERENCE_BLACKOUT_RE.search(raw_source_prompt)
                else "true",
            }
        )
    for number, asset_id in enumerate(reference_video_asset_ids, 1):
        asset = by_id.get(asset_id)
        if asset is None:
            continue
        output.append(
            {
                "asset_id": asset.id,
                "target_id": str(asset.target_id or ""),
                "label": f"<Video {number}>",
                "name": asset.name or "previous segment video",
                "role": "continuity_video",
                "anchor": asset.anchor_code or "",
                "use": "final motion phase, camera path, timing, screen direction, and entrance continuity",
                "subject_name": "",
                "source_description": "",
                "visual_age": "",
                "video_safe": "true",
            }
        )
    for number, asset_id in enumerate(reference_audio_asset_ids, 1):
        asset = by_id.get(asset_id)
        if asset is None:
            continue
        subject_name = subject_names.get(str(asset.target_id or ""), "")
        paired_subject_label = next(
            (
                item.get("label") or ""
                for item in output
                if item.get("role") == "character"
                and item.get("target_id") == str(asset.target_id or "")
            ),
            "",
        )
        output.append(
            {
                "asset_id": asset.id,
                "target_id": str(asset.target_id or ""),
                "label": f"<Audio {number}>",
                "name": subject_name or asset.name or "character voice",
                "role": "voice",
                "anchor": asset.anchor_code or "",
                "use": "voiceprint, speaking rate, breath pattern, articulation, and emotional delivery",
                "subject_name": subject_name,
                "paired_subject_label": paired_subject_label,
                "source_description": "",
                "visual_age": "",
                "video_safe": "true",
            }
        )
    return output


def _continuity_contract(
    segment: StoryboardSegment,
    previous_segment: StoryboardSegment | None,
    scene: ScriptScene | None,
    storyboard: dict[str, Any],
) -> dict[str, Any]:
    """Build the authoritative entrance state for an independently generated segment."""
    previous_cached = dict(previous_segment.seven_seg_json or {}) if previous_segment else {}
    previous_storyboard = (
        previous_cached.get("storyboard")
        if isinstance(previous_cached.get("storyboard"), dict)
        else {}
    )
    previous_exit = dict(previous_storyboard.get("exit_frame") or {})
    planned_entrance = dict(storyboard.get("entrance_frame") or {})
    effective_entrance = previous_exit or planned_entrance
    fields = ("characters", "hands", "props", "light", "axis", "unfinished_action")
    mismatches = [
        key
        for key in fields
        if previous_exit.get(key)
        and planned_entrance.get(key)
        and str(previous_exit[key]).strip() != str(planned_entrance[key]).strip()
    ]
    previous_shots = sorted(previous_segment.shots, key=lambda item: item.shot_no) if previous_segment else []
    current_shots = sorted(segment.shots, key=lambda item: item.shot_no)
    background_anchors = (
        bg_anchors_mod.derive_for_scene(
            location=str(scene.location or ""),
            int_ext=str(scene.int_ext or ""),
            time_of_day=str(scene.time_of_day or ""),
            character_names=[str(name) for name in (scene.characters_json or []) if str(name).strip()],
            manual=list(scene.bg_anchor_json or []),
        )
        if scene
        else []
    )
    return {
        "has_previous_segment": previous_segment is not None,
        "previous_segment_no": previous_segment.segment_no if previous_segment else None,
        "previous_exit_frame": previous_exit,
        "planned_entrance_frame": planned_entrance,
        "effective_entrance_frame": effective_entrance,
        "entrance_mismatches_repaired": mismatches,
        "current_exit_frame": dict(storyboard.get("exit_frame") or {}),
        "previous_last_shot": (
            {
                "shot_no": previous_shots[-1].shot_no,
                "state_after": previous_shots[-1].state_after,
                "action": previous_shots[-1].action,
                "shot_size": previous_shots[-1].shot_size,
                "camera_view": previous_shots[-1].camera_view,
            }
            if previous_shots
            else {}
        ),
        "current_first_shot": (
            {
                "shot_no": current_shots[0].shot_no,
                "state_before": current_shots[0].state_before,
                "action": current_shots[0].action,
                "shot_size": current_shots[0].shot_size,
                "camera_view": current_shots[0].camera_view,
            }
            if current_shots
            else {}
        ),
        "background_anchors": background_anchors,
    }


def _instruction(mode: str, duration: int, shot_count: int) -> str:
    if mode == "first_last":
        return (
            "How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns "
            f"with the 0.00-second mark of the target video; Picture 2 (from Shot {shot_count}) aligns "
            f"with the {duration:.2f}-second mark of the target video."
        )
    if mode == "first":
        return "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced."
    if mode == "last":
        return (
            "How the reference pictures align with the target video — "
            f"<Picture 1> (from [Shot {shot_count}]) aligns with the {duration:.2f}-second mark of the target video."
        )
    return ""


async def _compile_h3_prompt(
    session: AsyncSession,
    owner_id: str,
    segment_id: str,
    *,
    first_frame_asset_id: str | None = None,
    last_frame_asset_id: str | None = None,
    reference_asset_ids: list[str] | None = None,
    reference_video_asset_ids: list[str] | None = None,
    reference_audio_asset_ids: list[str] | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    from app.domain.services import activity_log, agent_service, project_service

    segment = await session.scalar(
        select(StoryboardSegment)
        .where(StoryboardSegment.id == segment_id)
        .options(selectinload(StoryboardSegment.shots))
    )
    if segment is None:
        raise NotFound("分镜段不存在", detail={"segment_id": segment_id})
    project = await project_service.get_project(session, owner_id, segment.project_id)
    duration = int(segment.target_duration_s or 0)
    if duration not in catalog.VIDEO_DURATIONS:
        raise ValidationError(
            f"段{segment.segment_no} 时长 {duration}s 不是 H3 合法档位",
            code="h3_duration_invalid",
            hint="H3 生成段需为 4–15 秒整数；超出范围时请重新执行智能体拆镜",
        )
    refs = [value for value in (reference_asset_ids or []) if value]
    video_refs = [value for value in (reference_video_asset_ids or []) if value]
    audio_refs = [value for value in (reference_audio_asset_ids or []) if value]
    if len(audio_refs) > 3:
        raise ValidationError(
            f"参考音频最多 3 个，当前 {len(audio_refs)} 个",
            code="h3_reference_audio_limit",
            hint="单段出现超过 3 个有台词角色时，请重新拆分生成段",
        )
    if len(refs) + len(video_refs) + len(audio_refs) > 12:
        raise ValidationError(
            "H3 参考图、视频和音频合计最多 12 个",
            code="h3_reference_total_limit",
        )
    if audio_refs and not (refs or video_refs):
        raise ValidationError(
            "H3 参考音频不能单独使用",
            code="h3_reference_audio_requires_visual",
            hint="至少同时绑定一张人物/场景参考图或一个参考视频",
        )
    mode = mode_from_inputs(
        first_frame=first_frame_asset_id,
        last_frame=last_frame_asset_id,
        reference_ids=[*refs, *video_refs, *audio_refs],
    )
    if mode == "text":
        # 无图 T2VA 同属三字段，但产品主流程要求用户明确选择素材；保留服务能力。
        mode = "text"
    scene = await session.get(ScriptScene, segment.scene_id)
    previous_segment = await session.scalar(
        select(StoryboardSegment)
        .where(
            StoryboardSegment.scene_id == segment.scene_id,
            StoryboardSegment.segment_no < segment.segment_no,
        )
        .order_by(StoryboardSegment.segment_no.desc())
        .options(selectinload(StoryboardSegment.shots))
        .limit(1)
    )
    cached = dict(segment.seven_seg_json or {})
    storyboard = cached.get("storyboard") if isinstance(cached.get("storyboard"), dict) else {}
    shots = [
        {
            "shot_no": shot.shot_no,
            "duration_s": float(shot.duration_s or 0),
            "shot_size": shot.shot_size,
            "camera_view": shot.camera_view,
            "camera_move": shot.camera_move,
            "anchor_character": shot.anchor_character,
            "narrative_function": shot.narrative_function,
            "action": shot.action,
            "expression": shot.expression,
            "state_before": shot.state_before,
            "state_after": shot.state_after,
            "dialogue": shot.dialogue,
            "emphasis": shot.emphasis,
            "tone": shot.tone,
            "sound": shot.sound,
            "light": shot.light,
        }
        for shot in sorted(segment.shots, key=lambda item: item.shot_no)
    ]
    manifest = await _asset_manifest(
        session,
        segment.project_id,
        mode=mode,
        first_frame_asset_id=first_frame_asset_id,
        last_frame_asset_id=last_frame_asset_id,
        reference_asset_ids=refs,
        reference_video_asset_ids=video_refs,
        reference_audio_asset_ids=audio_refs,
    )
    if previous_segment is not None and mode == "refs" and not any(
        item.get("role") in {"continuity", "continuity_video"}
        and item.get("target_id") == previous_segment.id
        for item in manifest
    ):
        raise ValidationError(
            f"第 {segment.segment_no} 段缺少上一段真实视频或尾帧连续性参考",
            code="h3_continuity_reference_missing",
            detail={
                "segment_id": segment.id,
                "previous_segment_id": previous_segment.id,
                "previous_segment_no": previous_segment.segment_no,
            },
            hint=(
                f"先生成第 {previous_segment.segment_no} 段视频并选择关联该视频；"
                "也可在生成视频区改用已登记的真实尾帧承接"
            ),
        )
    unsafe_storyboards = [
        item for item in manifest if item.get("role") == "storyboard" and item.get("video_safe") == "false"
    ]
    if unsafe_storyboards:
        raise ValidationError(
            "当前故事板含黑场或吞没式画面，不适合作为 H3 视觉参考",
            code="h3_storyboard_reference_unsafe",
            detail={"asset_ids": [item.get("asset_id") for item in unsafe_storyboards]},
            hint="故事板仍用于预演；视频生成改用人物、场景、道具设定图与文字分镜",
        )
    continuity = _continuity_contract(segment, previous_segment, scene, storyboard)
    shot_timeline = _shot_timeline(shots)
    shot_linkage = _shot_linkage_report(shots)
    skill_contract = _h3_skill_contract()
    skill_revision = hashlib.sha256(skill_contract.encode()).hexdigest()[:16]
    fingerprint_source = json.dumps(
        {
            "mode": mode,
            "model": model or settings.llm_model,
            "compiler_revision": H3_COMPILER_REVISION,
            "skill_revision": skill_revision,
            "duration": duration,
            "shots": shots,
            "shot_timeline": shot_timeline,
            "shot_linkage": shot_linkage,
            "storyboard": storyboard,
            "continuity": continuity,
            "assets": manifest,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    fingerprint = hashlib.sha256(fingerprint_source.encode()).hexdigest()[:24]
    cache = cached.get("h3_prompt_cache") if isinstance(cached.get("h3_prompt_cache"), dict) else {}
    hit = cache.get(fingerprint) if isinstance(cache, dict) else None
    if isinstance(hit, dict) and hit.get("text"):
        return {**hit, "cached": True}

    required = REF_FIELDS if mode == "refs" else BASE_FIELDS
    source = {
        "mode": mode,
        "duration_seconds": duration,
        "ratio": segment.ratio,
        "style": (project.locks_json or {}).get("style_phrase") or (project.locks_json or {}).get("style_lock"),
        "scene": {
            "location": getattr(scene, "location", ""),
            "time_of_day": getattr(scene, "time_of_day", ""),
            "int_ext": getattr(scene, "int_ext", ""),
            "characters": getattr(scene, "characters_json", []) or [],
        },
        "shots": shots,
        "shot_timeline": shot_timeline,
        "shot_linkage_contract": shot_linkage,
        "storyboard_panels": storyboard.get("panels") or [],
        "entrance_frame": storyboard.get("entrance_frame") or {},
        "exit_frame": storyboard.get("exit_frame") or {},
        "continuity_contract": continuity,
        "assets_in_request_order": manifest,
        "upstream_seven_segment_prompt": str(cached.get("compiled_text") or ""),
    }
    detail_word_min = max(220, round(duration / 15 * 350))
    detail_word_max = max(420, round(duration / 15 * 500))
    # Deterministic continuity/storyboard/voice bindings are added after model output. Reserve room
    # so those required sentences do not push an otherwise valid response over H5's upper bound.
    voice_binding_words = 24 * len([item for item in manifest if item.get("role") == "voice"])
    detail_generation_max = max(detail_word_min, detail_word_max - 70 - voice_binding_words)
    system = f"""You are executing the installed Manju Lao Li V7.4.26 MiniMax H3 adapter.
The following excerpt is the runtime authority loaded from
short-drama-director/references/h3-adapter.md. Apply it to the supplied locked storyboard; this is a
P4 format conversion, so preserve the upstream action phases, performance, continuity, and dialogue.

<installed_skill_contract>
{skill_contract}
</installed_skill_contract>

Return one strict JSON object with these keys only, in this order: {json.dumps(required)}.

Hard rules:
- Write every field in English. Preserve Chinese dialogue verbatim only as <d>[Chinese] original text</d>.
- In the visual detail field, write [Shot 1] without a timecode. Start later shots with
  [Shot N] At 00:SS.mmm, followed by an official cut phrase such as "the camera cuts to".
- Use shot_timeline as a locked editorial schedule. [Shot 1] starts at 0.000 without a timecode; every
  later [Shot N] uses exactly its supplied start_seconds as At 00:SS.mmm. Do not merge, split, reorder,
  retime, or omit shots. Cover every supplied shot and storyboard action phase without adding plot.
  Target {detail_word_min}-{detail_generation_max} words for the visual detail.
- Treat every entry in shot_linkage_contract as a visible handoff. The preceding shot ends on its authored
  state_after; the next shot opens from that same pose, position, gaze, hand-and-prop state, screen direction,
  axis side, lighting, and unfinished action before advancing. Preserve a brief overlap of the action phase
  across the cut. State the concrete end and opening conditions in the two adjacent shot blocks.
- For Ref2VA, subject_definitions MUST be a JSON array of objects shaped
  {{"label":"<Subject 1>","definition":"English prose"}}. Labels may be <Subject N>, <Picture N>,
  <Video N>, or <Audio N>. Return exactly one object for every
  supplied label. Define the actual visible identity, appearance, environment, or storyboard purpose.
- For Ref2VA, summary starts exactly with "[reference generation]", names every supplied reference
  label, and states how those inputs combine into this target video.
- For Ref2VA, retention_analysis MUST be a JSON array of objects shaped
  {{"label":"<Subject 1>","scope":"appears in [Shot 1] and [Shot 2]",
  "marker":"fully_preserved","detail":"English prose"}}. Return exactly one object per supplied
  label. marker is only fully_preserved, partially_preserved, attribute_transfer, or weak_reference.
- For Ref2VA, detailed_description opens with 1-2 English sentences defining the visual style and
  how the references are used, before [Shot 1]. Each supplied label then appears in the actual shot
  description where it controls identity, environment, composition, or action-phase planning.
- [Shot 1] begins with a named <Subject N> and establishes initial composition, body orientation,
  visible appearance, environment anchors, lighting direction, and the exact starting action state.
  Every later shot specifies composition, screen direction, action change, camera path and speed,
  lighting continuity, and precisely timed physical sound. Keep all labels exactly as supplied.
- A storyboard sheet is weak_reference for action phases and composition, never a literal first frame.
- Treat continuity_contract.effective_entrance_frame as the authoritative opening state. When a previous
  segment exists, preserve its exit positions, facing directions, eyelines, hand occupancy, held props,
  unfinished action, axis side, lighting, and background anchors until the new action visibly changes them.
- A reference whose role is continuity is the previous segment's verified final frame. Use it in [Shot 1]
  as the opening blocking and scene-geometry reference while character and scene subjects preserve identity.
- A reference whose role is continuity_video is the previous segment video. Use only its ending motion
  phase, camera side and path, timing, screen direction, and final physical state to enter [Shot 1].
  Continue into the new action rather than replaying the previous clip; identity and environment remain
  controlled by the supplied character and scene references. Treat its soundtrack as non-authoritative;
  current source dialogue, assigned voice references, and overall_soundscape define the output audio.
- A reference whose role is voice supplies the named character's voiceprint, speaking rate, breath
  pattern, articulation, and emotional delivery. The spoken content is the exact new source dialogue
  supplied in the matching shot; align lip movement and performance to that line.
- Keep fixed doors, windows, stairs, railings, furniture, passages, and light sources in one spatial layout.
  Camera angle changes may change visibility and left-right projection, but must not move or duplicate them.
- Put physical/environment sounds only in overall_soundscape and music only in non_diegetic_music.
- Always emit non_diegetic_music. Use exactly "N/A" when the segment has no non-diegetic music.
- Keep readable visible action on screen through the segment. If the source ends on a blackout, place the
  cut to black only within the final 0.35 seconds and put no visible event after full black; sound may continue.
- Use positive visible descriptions. Do not emit negative instructions, @ anchors, Chinese workflow labels,
  internal rules, markdown, explanations, or any key outside the required list."""
    user = "Compile this segment. Output strict JSON only:\n" + json.dumps(source, ensure_ascii=False, indent=2)
    client = await agent_service._client_for(session, model)
    activity_log.record(
        "storyboard",
        f"H3 原生稿编译 · 段{segment.segment_no}",
        f"{mode} · {duration}s · {len(manifest)} 个参考素材 · 已载入漫剧老李 H3 权威规范 · 执行 H1~H15 门禁",
        status="pending",
        meta={
            "segment_id": segment.id,
            "mode": mode,
            "model": client.model,
            "phase": "h3_compile",
            "skill": "short-drama-director/references/h3-adapter.md",
            "skill_revision": skill_revision,
        },
        project_id=segment.project_id,
    )
    chunks: list[str] = []
    try:
        async with asyncio.timeout(H3_COMPILE_TIMEOUT_S):
            async for event in client.stream(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=0.2,
                max_tokens=H3_COMPILE_MAX_TOKENS,
                label=f"H3原生提示词 · 段{segment.segment_no} · {mode}",
                extra_body=_compile_extra_body(client),
            ):
                if event.kind == "text":
                    chunks.append(event.text)
    except TimeoutError as exc:
        output_chars = sum(len(chunk) for chunk in chunks)
        activity_log.record(
            "storyboard",
            f"H3 原生稿编译超时 · 段{segment.segment_no}",
            (
                f"总等待超过 {H3_COMPILE_TIMEOUT_S}s，已停止本次编译 · "
                f"模型 {client.model} · 正文增量 {output_chars} 字"
            ),
            status="fail",
            meta={
                "segment_id": segment.id,
                "mode": mode,
                "model": client.model,
                "output_chars": output_chars,
                "phase": "h3_timeout",
            },
            project_id=segment.project_id,
        )
        raise AppError(
            f"H3 提示词编译超过 {H3_COMPILE_TIMEOUT_S} 秒，已自动停止",
            code="h3_compile_timeout",
            http_status=504,
            hint="可直接重试；若连续超时，请切换较快的大脑模型后再编译",
        ) from exc

    try:
        raw_fields = _json_object("".join(chunks))
        fields = {
            key: _normalize_incidental_cjk(
                _normalize_dialogue_tags(str(raw_fields.get(key) or "").strip())
            )
            for key in required
            if key not in {"subject_definitions", "summary", "retention_analysis"}
        }
        if mode == "refs":
            fields["subject_definitions"] = _normalize_incidental_cjk(
                _render_subject_definitions(raw_fields.get("subject_definitions"), manifest)
            )
            fields["summary"] = _normalize_incidental_cjk(
                _ensure_voice_summary_labels(
                    _remove_unsupplied_storyboard_claim(
                        _normalize_ref_summary(raw_fields.get("summary")), manifest
                    ),
                    manifest,
                )
            )
            fields["retention_analysis"] = _normalize_incidental_cjk(
                _render_retention_analysis(raw_fields.get("retention_analysis"), manifest, len(shots))
            )
            fields["detailed_description"] = _bind_storyboard_references(
                fields["detailed_description"], manifest
            )
            for key in REF_FIELDS:
                fields[key] = _clean_workflow_language(fields[key])
            fields["detailed_description"] = _dedupe_shot_labels(
                fields["detailed_description"]
            )
        fields["non_diegetic_music"] = _normalize_non_diegetic_music(
            raw_fields.get("non_diegetic_music")
        )
        detail_key = "detailed_description" if mode == "refs" else "integrated_multimodal_description"
        fields[detail_key] = _ensure_source_dialogues(fields[detail_key], shots)
        fields[detail_key] = _ensure_shot_handoffs(fields[detail_key], len(shots))
        instruction = _instruction(mode, duration, len(shots))
        if instruction:
            fields["instruction"] = instruction
        issues = validate_fields(fields, mode=mode, duration=duration)
        issues.extend(_validate_shot_plan(fields[detail_key], shots))
        has_continuity_material = any(
            item.get("role") in {"continuity", "continuity_video"} for item in manifest
        )
        if continuity.get("has_previous_segment") and not has_continuity_material:
            issues.append(
                {
                    "rule": "H14",
                    "severity": "warn",
                    "message": "本段已继承上一段出口状态，但尚未绑定上一段真实尾帧，人物精确站位可能漂移",
                }
            )
        prompt_body = "\n".join(str(fields.get(key) or "") for key in required)
        tagged_dialogues = _dialogue_tag_values(prompt_body)
        missing_dialogues = [
            shot["dialogue"]
            for shot in shots
            if shot.get("dialogue") and str(shot["dialogue"]).strip() not in tagged_dialogues
        ]
        if missing_dialogues:
            issues.append(
                {
                    "rule": "H7",
                    "severity": "fail",
                    "message": f"原台词没有逐字进入 H3 <d>：{missing_dialogues[:3]}",
                }
            )
        failures = [item for item in issues if item["severity"] == "fail"]
        if failures:
            raise ValueError("；".join(item["message"] for item in failures))
    except (ValueError, json.JSONDecodeError) as exc:
        reason = str(exc)
        activity_log.record(
            "storyboard",
            f"H3 原生稿门禁失败 · 段{segment.segment_no}",
            reason,
            status="fail",
            meta={"segment_id": segment.id, "mode": mode, "model": client.model, "phase": "h3_gate"},
            project_id=segment.project_id,
        )
        raise ValidationError(
            "H3 原生提示词未通过门禁，已停止视频提交",
            code="h3_prompt_gate_failed",
            detail={"reason": reason, "segment_id": segment.id, "mode": mode},
            hint=f"门禁原因：{reason}",
        ) from exc

    text = format_prompt(fields, mode=mode)
    result = {
        "text": text,
        "fields": {key: fields[key] for key in required},
        "mode": mode,
        "duration": duration,
        "issues": issues,
        "panel_coverage": _panel_coverage(storyboard),
        "shot_linkage": shot_linkage,
        "continuity": {
            "previous_segment_no": continuity.get("previous_segment_no"),
            "used_previous_exit": bool(continuity.get("previous_exit_frame")),
            "entrance_mismatches_repaired": continuity.get("entrance_mismatches_repaired") or [],
            "continuity_picture_bound": any(item.get("role") == "continuity" for item in manifest),
            "continuity_video_bound": any(
                item.get("role") == "continuity_video" for item in manifest
            ),
            "voice_references_bound": len(
                [item for item in manifest if item.get("role") == "voice"]
            ),
        },
        "fingerprint": fingerprint,
        "cached": False,
    }
    # scene_video_plan recompiles the seven-section intermediate while the UI is open. Merge under
    # a row lock so that its commit and this cache write cannot overwrite each other's JSON keys.
    locked_segment = await session.scalar(
        select(StoryboardSegment)
        .where(StoryboardSegment.id == segment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_segment is None:
        raise NotFound("分镜段不存在", detail={"segment_id": segment.id})
    latest = dict(locked_segment.seven_seg_json or {})
    latest_cache = dict(latest.get("h3_prompt_cache") or {})
    latest_cache[fingerprint] = result
    latest["h3_prompt_cache"] = latest_cache
    locked_segment.seven_seg_json = latest
    await session.commit()
    activity_log.record(
        "storyboard",
        f"H3 原生稿通过 · 段{segment.segment_no}",
        f"{len(text)} 字符 · {len(required)} 字段 · H1~H15 无阻断项",
        status="ok",
        meta={"segment_id": segment.id, "mode": mode, "chars": len(text), "phase": "h3_ready"},
        project_id=segment.project_id,
    )
    return result


async def compile_h3_prompt(
    session: AsyncSession,
    owner_id: str,
    segment_id: str,
    *,
    first_frame_asset_id: str | None = None,
    last_frame_asset_id: str | None = None,
    reference_asset_ids: list[str] | None = None,
    reference_video_asset_ids: list[str] | None = None,
    reference_audio_asset_ids: list[str] | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """同一生成段只允许一个 H3 编译任务；重复请求排队后直接命中缓存。"""
    lock = _COMPILE_LOCKS.setdefault(segment_id, asyncio.Lock())
    async with lock:
        return await _compile_h3_prompt(
            session,
            owner_id,
            segment_id,
            first_frame_asset_id=first_frame_asset_id,
            last_frame_asset_id=last_frame_asset_id,
            reference_asset_ids=reference_asset_ids,
            reference_video_asset_ids=reference_video_asset_ids,
            reference_audio_asset_ids=reference_audio_asset_ids,
            model=model,
        )


__all__ = [
    "compile_h3_prompt",
    "format_prompt",
    "mode_from_inputs",
    "parse_formatted_prompt",
    "validate_fields",
    "validate_h3_text",
]
