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
from app.domain.services import asset_service, script_service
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
H3_COMPILER_REVISION = 20

_REF_LABEL_RE = re.compile(r"<(?:Subject|Picture|Video|Audio)\s+\d+>")
_SUMMARY_PREFIX_RE = re.compile(r"^\[reference generation(?:\s*\+[^\]]+)?\]\s*", re.I)
_REPEATED_ONOMATOPOEIA_RE = re.compile(
    r"[“\"「]?([啪砰咚哐嗒哒咔])(?:\s*[、,，·]\s*\1){1,}[”\"」]?"
)

_BLACKOUT_RE = re.compile(
    r"(?:solid|full|pure)\s+black|black(?:out|\s+screen)|fade(?:s|d)?\s+(?:fully\s+)?to\s+black|"
    r"纯黑|全黑|黑场|切入黑场|淡出至黑",
    re.I,
)
_FINAL_BLACKOUT_SECONDS = r"0\.(?:[1-6]\d?|7[0-5]?)"
_FINAL_FRACTION_BLACKOUT_RE = re.compile(
    rf"(?:final|last)\s+{_FINAL_BLACKOUT_SECONDS}\s*(?:seconds?|s)\b.{{0,100}}"
    r"(?:(?:solid|full|pure)\s+black|black(?:out|\s+screen)|fade(?:s|d)?\s+(?:fully\s+)?to\s+black)|"
    r"(?:(?:solid|full|pure)\s+black|black(?:out|\s+screen)|fade(?:s|d)?\s+(?:fully\s+)?to\s+black)"
    rf".{{0,100}}(?:final|last)\s+{_FINAL_BLACKOUT_SECONDS}\s*(?:seconds?|s)\b|"
    rf"(?:最后|结尾)\s*{_FINAL_BLACKOUT_SECONDS}\s*秒.{{0,100}}(?:纯黑|全黑|黑场)|"
    rf"(?:纯黑|全黑|黑场).{{0,100}}(?:最后|结尾)\s*{_FINAL_BLACKOUT_SECONDS}\s*秒",
    re.I | re.S,
)
_VISIBLE_AFTER_BLACKOUT_RE = re.compile(
    r"\b(?:dust|silhouette|figure|body|face|hand|ledger|book|light|shadow)\b.{0,80}"
    r"\b(?:appears?|rises?|falls?|moves?|settles?|remains?|visible|seen)\b|"
    r"(?:灰尘|剪影|人物|身体|脸|手|账本|书|光|影子).{0,40}(?:出现|升起|坠落|移动|落定|仍可见)",
    re.I | re.S,
)


@lru_cache(maxsize=1)
def _h3_skill_contract() -> str:
    """Verify the installed skill and expose its Chinese runtime contract.

    The upstream reference contains an English rewrite branch. This project deliberately disables that
    branch: Lao Li's shot, continuity, asset and sound rules remain authoritative, while content prose is
    emitted directly in Chinese.
    """
    path = settings.skills_root / "short-drama-director" / "references" / "h3-adapter.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"缺少漫剧老李 H3 权威规范：{path}") from exc
    start = text.find("## 二、")
    end = text.find("## 五、")
    if start < 0 or end <= start:
        raise RuntimeError("漫剧老李 h3-adapter.md 结构不完整")
    return """漫剧老李 H3 中文运行合同：
1. 保留上游分镜的镜头数量、顺序、切点、动作相位、人物表演、原台词与段缝连续性，不扩写剧情。
2. 每个镜头写清主体、构图、景别、机位、屏幕方向、动作变化、运镜、光线和物理声音。
3. 人物、场景、道具、故事板、前段尾帧或视频、人物音色均按真实引用标签绑定；故事板只作动作相位与构图参考。
4. 相邻镜头继承人物站位、身体姿态、视线、手位、持物、轴线、背景锚点与未完成动作。
5. 固定门窗、楼梯、栏杆、家具、通道和光源保持同一空间结构，机位变化不改变物理布局。
6. 环境音与物理音写入 overall_soundscape，配乐写入 non_diegetic_music，原台词逐字写入 <d>[Chinese] 原文</d>。
7. 正文只写可见、可听的正向内容，不输出工作流名称、输入模式、载荷参数、内部规则、Markdown 或解释。
8. 内容正文直接使用中文；仅字段名、引用标签、保留度标记、[Shot N]、At 00:SS.mmm 与 [Chinese] 保持协议格式。"""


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
            addition = f" 角色说出：<d>[Chinese] {dialogue}</d>。"
            blackout = _BLACKOUT_RE.search(block)
            if blackout:
                # Keep the restored line before the entire blackout sentence, rather than
                # splicing it between "cuts to" and "solid black". A decimal point in
                # "0.35 seconds" is not a sentence boundary.
                sentence_ends = list(
                    re.finditer(
                        r"[。！？]|(?<!\d)[.!?](?!\d)(?=\s|$)",
                        block[: blackout.start()],
                    )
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
        return "无配乐"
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
    name = item.get("subject_name") or item.get("name") or "已提供的参考素材"
    role = item.get("role") or "reference"
    if role == "storyboard":
        return f"{label}：本段故事板参考，用于约束机位、主体站位、动作相位顺序与镜头推进。"
    if role == "continuity":
        return f"{label}：上一段经确认的尾帧，用于约束开场人物位置、朝向、视线、持物与场景结构。"
    if role == "continuity_video":
        return f"{label}：上一段视频的连续性参考，继承末尾动作相位、机位侧、运镜路径、节奏、屏幕方向与进入本段的物理状态。"
    if role == "voice":
        speaker = item.get("paired_subject_label") or "指定说话角色"
        return f"{label}：{speaker}的音色参考，约束本段新台词的声纹、语速、呼吸、咬字与情绪表达。"
    if role == "character":
        return f"{label}：{name}，人物身份与造型参考。"
    if role == "scene":
        return f"{label}：{name}，环境、空间布局、材质与光线参考。"
    if role == "prop":
        return f"{label}：{name}，道具外形、材质、磨损与尺度参考。"
    return f"{label}：{name}，视觉参考。"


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
        definition = re.sub(rf"^{re.escape(label)}\s*(?:is\s+|[:：\-]\s*)", "", definition, flags=re.I)
        visual_age = str(item.get("visual_age") or "").strip()
        if visual_age:
            definition = re.sub(
                r"\b(?:(?:about|around|approximately)\s+|~)?\d{1,3}-year-old\b",
                f"{visual_age}-year-old",
                definition,
                count=1,
                flags=re.I,
            )
        lines.append(f"{label}：{definition}" if definition else _default_subject_definition(item))
    return "\n".join(lines)


def _default_retention_line(item: dict[str, str], shot_count: int) -> str:
    label = item["label"]
    scope = ", ".join(f"[Shot {number}]" for number in range(1, shot_count + 1))
    if item.get("role") == "storyboard":
        return f"{label}（指导 {scope}）：weak_reference - 保留机位、主体站位、动作相位顺序与镜头流向。"
    if item.get("role") == "continuity":
        return f"{label}（控制 [Shot 1] 入口）：partially_preserved - 保留人物位置、朝向、视线、持物与场景结构，直到新动作明确改变。"
    if item.get("role") == "continuity_video":
        return f"{label}（控制 [Shot 1] 入口）：partially_preserved - 保留末尾动作相位、机位侧、运镜路径、节奏、屏幕方向与入口状态。"
    if item.get("role") == "voice":
        return f"{label}（用于本段对白）：attribute_transfer - 将声纹、语速、呼吸、咬字与情绪表达迁移到新台词。"
    role = item.get("role") or "reference"
    retained = {
        "character": "身份、面部结构、发型、服装、配饰与身体比例",
        "scene": "空间布局、建筑结构、材质、固定物件与光线方向",
        "prop": "外形、材质、磨损、尺度与识别细节",
    }.get(role, "可见身份与关键特征")
    return f"{label}（出现在 {scope}）：fully_preserved - 保留{retained}。"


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
        speaker = item.get("paired_subject_label") or "指定说话角色"
        value += f" {label} 为{speaker}提供本段新台词的声纹与表达方式。"
    return value


def _bind_storyboard_references(detail: str, manifest: list[dict[str, str]]) -> str:
    """Deterministically bind every supplied reference in the style opening."""
    missing_subjects = [
        item
        for item in manifest
        if item.get("role") in {"character", "scene", "prop", "reference"}
        and item["label"] not in detail
    ]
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
        and not missing_subjects
    ):
        return detail
    bindings: list[str] = []
    for item in missing_subjects:
        label = item["label"]
        name = item.get("subject_name") or item.get("name") or "参考素材"
        role = item.get("role") or "reference"
        if role == "character":
            bindings.append(f"人物{name}的身份、面部、发型、服装与身体比例由 {label} 锁定。")
        elif role == "scene":
            bindings.append(f"场景{name}的空间布局、固定结构、材质与光线由 {label} 锁定。")
        elif role == "prop":
            bindings.append(f"道具{name}的外形、材质、磨损与尺度由 {label} 锁定。")
        else:
            bindings.append(f"本段可见特征使用 {label} 作为参考。")
    if missing_continuity:
        bindings.append("开场构图使用 " + "、".join(missing_continuity) + " 保留人物位置、朝向、视线、持物与场景结构。")
    if missing_continuity_videos:
        bindings.append("入口动作、机位侧、运镜路径、节奏与屏幕方向承接 " + "、".join(missing_continuity_videos) + "，以其末态进入首镜并继续新动作。")
    for item in missing_voices:
        speaker = item.get("paired_subject_label") or "指定说话角色"
        bindings.append(f"{speaker}的新台词使用 {item['label']} 约束声纹、语速、呼吸、咬字与情绪表达。")
    if missing_storyboards:
        bindings.append("镜头推进使用 " + "、".join(missing_storyboards) + " 作为弱故事板参考，约束机位、主体站位、动作相位顺序与镜头流向。")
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
    value = re.sub(r"\b(?:Ref2VA|I2VA|FL2VA|L2VA)\b", "", value, flags=re.I)
    value = re.sub(r"\b(?:asset|character) plate\b", "character reference", value, flags=re.I)
    value = re.sub(r"\b(?:nine-grid )?scene plate\b", "scene reference", value, flags=re.I)
    value = re.sub(r"\bslot-compressed\b", "multi-view", value, flags=re.I)
    value = re.sub(r"\breference slots?\b", "references", value, flags=re.I)
    value = re.sub(
        r"(?:^|[;,.]\s*)\bfeed(?:ing)?\b[^.;\n]*(?:[.;]|$)",
        ".",
        value,
        flags=re.I,
    )
    value = re.sub(r"\b24\s*FPS\b\s*(?:with\s*)?", "", value, flags=re.I)
    value = re.sub(
        r"(?:21:9|16:9|9:16|4:3|3:4|1:1)\s*(?:竖屏|横屏|画幅|构图|vertical|horizontal)?\s*(?:aspect|composition)?\s*,?\s*",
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


def _sanitize_shot_prompt_text(value: Any, *, sound: bool = False) -> str:
    """Turn repeated written sound effects into executable H3 direction."""
    text = str(value or "").strip()

    def replace(match: re.Match[str]) -> str:
        count = len(re.findall(re.escape(match.group(1)), match.group(0)))
        if sound:
            return f"{count}次短促、自然的物体轻触声"
        return f"连续{count}次完成对应动作"

    return _REPEATED_ONOMATOPOEIA_RE.sub(replace, text)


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
    handoff = "开场动作承接上一镜末尾的身体姿态、视线、手位与道具状态、屏幕方向和未完成动作，再推进新节拍。"
    output = detail
    for shot_no in range(2, shot_count + 1):
        label = f"[Shot {shot_no}]"
        start = output.find(label)
        if start < 0:
            continue
        end = output.find(f"[Shot {shot_no + 1}]", start) if shot_no < shot_count else len(output)
        block = output[start:end]
        if re.search(r"\b(?:carries forward|continues from|preserves the preceding|maintains the preceding)\b|承接上一镜", block, re.I):
            continue
        sentence_match = re.search(r"。|(?<!\d)\.(?!\d)(?=\s|$)", block)
        insert_at = start + sentence_match.end() if sentence_match else start + len(label)
        prefix = output[:insert_at]
        separator = "" if not prefix or prefix[-1].isspace() else " "
        output = prefix + separator + handoff + " " + output[insert_at:]
    return re.sub(r"\s+", " ", output).strip()


def _camera_contract_rows(
    cached: dict[str, Any], shots: list[dict[str, Any]]
) -> tuple[str, list[dict[str, str]]]:
    """Return authored camera geometry, with explicit legacy fallbacks.

    Older segments only stored size/view/move. They keep working, but the prompt states that the
    missing world-space facts inherit the established axis instead of inventing exact coordinates.
    """
    axis = str(cached.get("axis") or "").strip()
    authored = {
        int(item.get("shot_no") or 0): item
        for item in (cached.get("camera_contract") or [])
        if isinstance(item, dict)
    }
    rows: list[dict[str, str]] = []
    for shot in shots:
        shot_no = int(shot.get("shot_no") or len(rows) + 1)
        item = authored.get(shot_no, {})
        anchor = str(shot.get("anchor_character") or "主体").strip() or "主体"
        direction_source = " ".join(
            str(shot.get(key) or "") for key in ("state_before", "action", "state_after")
        )
        direction_match = re.search(
            r"(?:从)?画面(?:左|右)(?:侧)?(?:向|转向|移向|走向)?画面(?:左|右)(?:侧)?|"
            r"(?:向左|向右|左移|右移|左看|右看|看向左侧|看向右侧)",
            direction_source,
        )
        rows.append(
            {
                "shot_no": str(shot_no),
                "axis": str(item.get("axis") or axis).strip(),
                "camera_position": str(item.get("camera_position") or f"按{shot.get('camera_view') or '既定视角'}观察{anchor}，位置继承本场已建立空间").strip(),
                "camera_side": str(item.get("camera_side") or ("保持本场主轴已建立侧" if axis else "沿用上一镜已建立机位侧")).strip(),
                "screen_direction": str(item.get("screen_direction") or (direction_match.group(0) if direction_match else "继承上一镜已建立的视线与运动方向")).strip(),
                "background_anchor": str(item.get("background_anchor") or "保持上一镜可辨的固定门窗、家具、通道与光源关系").strip(),
            }
        )
    return axis, rows


def _ensure_camera_contract(
    detail: str,
    shots: list[dict[str, Any]],
    *,
    axis: str,
    camera_rows: list[dict[str, str]],
) -> str:
    """Inject one deterministic world-space camera contract into every H3 shot."""
    output = detail
    rows = {int(item.get("shot_no") or 0): item for item in camera_rows}
    for shot in shots:
        shot_no = int(shot.get("shot_no") or 0)
        row = rows.get(shot_no, {})
        label_pattern = re.compile(
            rf"(\[Shot\s+{shot_no}\](?:\s+At\s+00:\d{{2}}\.\d{{3}})?\s*)",
            re.I,
        )
        match = label_pattern.search(output)
        if not match:
            continue
        contract = (
            f"机位合同：{shot.get('shot_size') or '既定景别'}，"
            f"{shot.get('camera_view') or '既定视角'}，{shot.get('camera_move') or '既定运镜'}；"
            f"摄影机位置：{row.get('camera_position') or '继承本场已建立空间'}；"
            f"关系轴：{row.get('axis') or axis or '沿用当前人物与行动目标形成的有效轴线'}；"
            f"机位侧：{row.get('camera_side') or '沿用已建立侧'}；"
            f"屏幕方向：{row.get('screen_direction') or '继承前镜方向'}；"
            f"背景锚点：{row.get('background_anchor') or '继承固定空间地标'}。"
        )
        output = output[: match.end()] + contract + output[match.end() :]
    return re.sub(r"\s+", " ", output).strip()


def _ensure_stage_layout(
    detail: str,
    shots: list[dict[str, Any]],
    layout: Any,
) -> str:
    """把导演台坐标翻译成 H3 能理解的相对站位，不向正文泄漏工程坐标。"""
    if (
        not isinstance(layout, dict)
        or layout.get("source") != "manual"
        or layout.get("confirmed") is not True
    ):
        return detail
    layout_shots = {
        int(item.get("shot_no") or 0): item
        for item in (layout.get("shots") or [])
        if isinstance(item, dict)
    }
    fixed_labels = [
        str(item.get("label") or "").strip()
        for item in (layout.get("fixed_anchors") or [])
        if isinstance(item, dict) and str(item.get("label") or "").strip()
    ][:4]
    props = [
        f"{str(item.get('label') or '道具')}位于{str(item.get('position_label') or '中央表演区')}"
        for item in (layout.get("props") or [])
        if isinstance(item, dict)
    ][:4]
    output = detail
    for shot in shots:
        shot_no = int(shot.get("shot_no") or 0)
        item = layout_shots.get(shot_no)
        if not isinstance(item, dict):
            continue
        characters = [
            f"{str(character.get('label') or '人物')}保持在{str(character.get('position_label') or '既定位置')}"
            for character in (item.get("characters") or [])
            if isinstance(character, dict)
        ][:8]
        camera = item.get("camera") if isinstance(item.get("camera"), dict) else {}
        clauses = [*characters]
        if camera:
            clauses.append(
                f"摄影机位于{str(camera.get('position_label') or '既定位置')}，"
                f"保持{str(camera.get('camera_side') or '已建立侧')}"
            )
        clauses.extend(props)
        if fixed_labels:
            clauses.append(f"固定地标{ '、'.join(fixed_labels) }的相对位置不变")
        if not clauses:
            continue
        label_pattern = re.compile(
            rf"(\[Shot\s+{shot_no}\](?:\s+At\s+00:\d{{2}}\.\d{{3}})?\s*)",
            re.I,
        )
        match = label_pattern.search(output)
        if match:
            text = "场景调度：" + "；".join(clauses) + "。"
            output = output[: match.end()] + text + output[match.end() :]
    return re.sub(r"\s+", " ", output).strip()


def _stage_layout_for_prompt(layout: Any) -> dict[str, Any] | None:
    """Strip editor coordinates before sending the director layout to the language model."""
    if (
        not isinstance(layout, dict)
        or layout.get("source") != "manual"
        or layout.get("confirmed") is not True
    ):
        return None
    return {
        "scene": str(layout.get("scene_label") or ""),
        "zone": str(layout.get("zone_label") or ""),
        "axis": str(layout.get("axis_label") or ""),
        "fixed_anchors": [
            {
                "label": str(item.get("label") or ""),
                "position": str(item.get("position_label") or ""),
            }
            for item in (layout.get("fixed_anchors") or [])
            if isinstance(item, dict)
        ],
        "props": [
            {
                "label": str(item.get("label") or ""),
                "position": str(item.get("position_label") or ""),
            }
            for item in (layout.get("props") or [])
            if isinstance(item, dict)
        ],
        "shots": [
            {
                "shot_no": int(item.get("shot_no") or 0),
                "characters": [
                    {
                        "label": str(character.get("label") or ""),
                        "position": str(character.get("position_label") or ""),
                    }
                    for character in (item.get("characters") or [])
                    if isinstance(character, dict)
                ],
                "camera": {
                    "position": str((item.get("camera") or {}).get("position_label") or ""),
                    "side": str((item.get("camera") or {}).get("camera_side") or ""),
                    "background_anchor": str((item.get("camera") or {}).get("background_anchor") or ""),
                },
            }
            for item in (layout.get("shots") or [])
            if isinstance(item, dict) and isinstance(item.get("camera"), dict)
        ],
    }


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
    # 统计英文信息单位时不重复计算对白与画内文字中的中文；正文中文本身允许存在。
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
    if "@CHR-" in body or "@SCN-" in body or "@PRP-" in body or "【" in body:
        issues.append({"rule": "H2", "severity": "fail", "message": "H3 正文残留七段式栏名或 @ 锚点"})
    if _NEGATIVE_RE.search(body):
        issues.append({"rule": "H8", "severity": "fail", "message": "H3 正文含否定式指导，应改写为正向可见内容"})
    for key in required:
        match = _WORKFLOW_LEAK_RE.search(str(fields.get(key) or ""))
        if match:
            issues.append({
                "rule": "H8",
                "severity": "fail",
                "message": f"H3 字段 {key} 泄漏输入模式、投喂操作或载荷参数：{match.group(0)!r}",
            })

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
            not _REF_LABEL_RE.match(line) or not re.search(r"\s+is\s+|[:：]", line)
            for line in definition_lines
        ):
            issues.append(
                {
                    "rule": "H5",
                    "severity": "fail",
                    "message": "subject_definitions 必须每行以引用标签开头并定义一个实际输入",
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
        style_units = len(_CJK_RE.findall(style_opening)) + len(
            re.findall(r"\b[A-Za-z][\w'-]*\b", style_opening)
        )
        if style_units < 8:
            issues.append({"rule": "H5", "severity": "fail", "message": "Ref2VA detailed_description 必须在 [Shot 1] 前声明画面风格与引用方式"})
        detail_units = len(_CJK_RE.findall(detail)) + len(
            re.findall(r"\b[A-Za-z][\w'-]*\b", _strip_allowed_cjk(detail))
        )
        detail_min = max(80, round(duration / 15 * 280))
        if detail_units < detail_min:
            issues.append(
                {
                    "rule": "H5",
                    "severity": "fail",
                    "message": f"detailed_description 至少需 {detail_min} 个中英文信息单位，当前 {detail_units}",
                }
            )

    dialogue_tags = re.findall(r"<d>(.*?)</d>", body, flags=re.S | re.I)
    if any(_CJK_RE.search(item) and not item.strip().startswith("[Chinese]") for item in dialogue_tags):
        issues.append({"rule": "H4", "severity": "fail", "message": "中文对白必须以 <d>[Chinese] 开头"})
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
        location = str(scene.location or scene.asset_location or "").strip()
        if location:
            subject_names[subject_id("scene", location)] = location
        mother = str(scene.asset_location or "").strip()
        if mother:
            subject_names.setdefault(subject_id("scene", mother), mother)
    canonical_anchors = script_service.subject_target_anchor_map(
        await script_service.subject_anchors(session, project_id)
    )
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
                "anchor": canonical_anchors.get(
                    str(asset.target_id or ""), asset.anchor_code or ""
                ),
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
        return f"参考图对齐目标视频：Picture 1（来自 Shot 1）对应 0.00 秒；Picture 2（来自 Shot {shot_count}）对应 {duration:.2f} 秒。"
    if mode == "first":
        return "目标视频 0.00 秒完整参考 <Picture 1>（来自 [Shot 1]）。"
    if mode == "last":
        return f"参考图对齐目标视频：<Picture 1>（来自 [Shot {shot_count}]）对应 {duration:.2f} 秒。"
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
    stage_layout = cached.get("stage_layout") if isinstance(cached.get("stage_layout"), dict) else None
    shots = [
        {
            "shot_no": shot.shot_no,
            "duration_s": float(shot.duration_s or 0),
            "shot_size": shot.shot_size,
            "camera_view": shot.camera_view,
            "camera_move": shot.camera_move,
            "anchor_character": shot.anchor_character,
            "narrative_function": shot.narrative_function,
            "action": _sanitize_shot_prompt_text(shot.action),
            "expression": shot.expression,
            "state_before": shot.state_before,
            "state_after": shot.state_after,
            "dialogue": shot.dialogue,
            "emphasis": shot.emphasis,
            "tone": shot.tone,
            "sound": _sanitize_shot_prompt_text(shot.sound, sound=True),
            "light": shot.light,
        }
        for shot in sorted(segment.shots, key=lambda item: item.shot_no)
    ]
    camera_axis, camera_contract = _camera_contract_rows(cached, shots)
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
            "camera_axis": camera_axis,
            "camera_contract": camera_contract,
            "stage_layout": stage_layout,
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
        "storyboard_panels": [
            {
                **panel,
                "description": _sanitize_shot_prompt_text(panel.get("description")),
            }
            for panel in (storyboard.get("panels") or [])
            if isinstance(panel, dict)
        ],
        "entrance_frame": storyboard.get("entrance_frame") or {},
        "exit_frame": storyboard.get("exit_frame") or {},
        "camera_contract": {
            "axis": camera_axis,
            "blocking": str(cached.get("blocking") or ""),
            "shots": camera_contract,
        },
        "stage_layout": _stage_layout_for_prompt(stage_layout),
        "continuity_contract": continuity,
        "assets_in_request_order": manifest,
        "upstream_seven_segment_prompt": _sanitize_shot_prompt_text(
            cached.get("compiled_text") or ""
        ),
    }
    detail_word_min = max(80, round(duration / 15 * 280))
    system = f"""你是漫剧老李 V7.4.26 的 MiniMax H3 中文提示词编译器。

<漫剧老李中文运行合同>
{skill_contract}
</漫剧老李中文运行合同>

只输出一个严格 JSON 对象，字段仅限并按顺序排列：{json.dumps(required)}。

执行规则：
- 内容正文全程使用中文，不经过英文转译；协议字段名、引用标签、保留度标记、[Shot N]、At 00:SS.mmm 和 [Chinese] 保持原格式。
- 原台词逐字写入 <d>[Chinese] 原文</d>；环境音与物理音只写入 overall_soundscape，配乐只写入 non_diegetic_music；没有配乐填“无配乐”。
- 动作正文不得用“啪、啪、啪”等拟声词代替可拍摄动作；写清手、物体、方向、力度、落点与停顿。声音层写材质、音量和次数，保持自然克制。
- [Shot 1] 不带时间码；后续镜头严格使用 shot_timeline 提供的切点，以 [Shot N] At 00:SS.mmm 开头并用中文写“镜头切至”。
- 镜头数量、顺序、时长、动作相位、表演和剧情全部锁定，不合并、不拆分、不改序、不改时、不增写剧情。
- 相邻镜头必须明确承接上一镜的终态：人物位置、姿态、视线、手位、持物、屏幕方向、轴线侧、光线、背景锚点和未完成动作。
- camera_contract 是逐镜权威机位合同；每镜严格继承其中的摄影机相对位置、主轴侧、屏幕方向和背景锚点。换景别或视角只改变画框与遮挡关系，不擅自换轴侧或搬动固定空间。
- stage_layout 是导演台确认的逐镜人物站位、摄影机区域与固定空间锚点；只把它翻译为自然的相对空间关系，不输出百分比坐标或工程字段。
- subject_definitions 返回对象数组，每项结构为 {{"label":"<Subject 1>","definition":"中文描述"}}，真实定义每个输入引用。
- summary 以 [reference generation] 开头，列出所有输入标签，并用中文说明这些素材如何共同生成本段。
- retention_analysis 返回对象数组，每项包含 label、scope、marker、detail；marker 仅可使用合法保留度标记，其他内容写中文。
- detailed_description 在 [Shot 1] 前用一至两句中文声明画面风格与引用方式，正文至少 {detail_word_min} 个中英文信息单位，不设上限。
- 每个输入标签必须在实际受其控制的镜头中出现；故事板仅约束机位、主体站位、动作相位顺序和镜头流向。
- 首镜写清具名主体、初始构图、身体朝向、外观、环境锚点、光线方向和动作起态；后续镜头补齐构图、屏幕方向、动作变化、运镜路径与速度、光线连续性和物理声音。
- continuity_contract.effective_entrance_frame 是权威入口状态；上一段尾帧或视频只提供入口站位、空间结构、末尾动作相位、机位侧、运镜路径、节奏和屏幕方向。
- 人物音频引用约束对应角色的新台词声纹、语速、呼吸、咬字和情绪表达。
- 固定门窗、楼梯、栏杆、家具、通道与光源保持同一空间布局；视角改变只改变遮挡和投影关系。
- 若原分镜以黑场收尾，黑场只放在最后 0.35 秒内，纯黑之后只允许声音继续。
- 正文只写正向可见或可听内容；不得输出输入模式名、投喂操作、载荷参数、内部规则、@ 锚点、七段式栏名、Markdown 或解释。"""
    user = "直接把这个生成段编译成中文 H3 原生结构，只输出严格 JSON：\n" + json.dumps(source, ensure_ascii=False, indent=2)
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
            key: _normalize_dialogue_tags(str(raw_fields.get(key) or "").strip())
            for key in required
            if key not in {"subject_definitions", "summary", "retention_analysis"}
        }
        if mode == "refs":
            fields["subject_definitions"] = _render_subject_definitions(
                raw_fields.get("subject_definitions"), manifest
            )
            fields["summary"] = _ensure_voice_summary_labels(
                _remove_unsupplied_storyboard_claim(
                    _normalize_ref_summary(raw_fields.get("summary")), manifest
                ),
                manifest,
            )
            fields["retention_analysis"] = _render_retention_analysis(
                raw_fields.get("retention_analysis"), manifest, len(shots)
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
        fields[detail_key] = _ensure_camera_contract(
            fields[detail_key],
            shots,
            axis=camera_axis,
            camera_rows=camera_contract,
        )
        fields[detail_key] = _ensure_stage_layout(
            fields[detail_key], shots, stage_layout
        )
        # Normalizers and deterministic binders can append text after the first cleanup pass.
        # Clean the final payload once more so the gate evaluates exactly what will be submitted.
        for key in required:
            fields[key] = _clean_workflow_language(str(fields.get(key) or ""))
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
            "H3 原生提示词未通过门禁，未保存本次编译结果",
            code="h3_prompt_gate_failed",
            detail={"reason": reason, "segment_id": segment.id, "mode": mode},
            hint=f"门禁原因：{reason}。修复提示词后再单独编译；查看提示词不会提交视频",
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
