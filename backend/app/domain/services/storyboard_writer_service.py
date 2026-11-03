"""漫剧老李技能驱动的文字分镜与故事板规划。

本服务只负责把一场已验收的正文交给 ``sd-storyboard-engine`` 设计，并把
总控要求的 H3 生成段、文字分镜和 CLEAN_GRID 面板链整理成可落库结构。
本地代码只校验技能合同，不再用“一拍一镜”的规则替导演做决定。
"""

from __future__ import annotations

import json
import re
from itertools import combinations_with_replacement
from pathlib import Path
from typing import Any

from app.config import settings
from app.domain import camera_rules
from app.errors import ValidationError
from app.logging import get_logger

log = get_logger(__name__)

SKILL_NAME = "sd-storyboard-engine"
SKILL_VERSION = "7.4.26"
MAX_SEGMENT_SECONDS = 15
H3_DURATIONS = tuple(range(4, 16))
MAX_SKILL_BRIEF_CHARS = 3200
# 分镜场次的推理量差异很大；Spark 会把 reasoning_content 也计入
# completion_tokens。应用侧不再设置 max_tokens，由模型自身上下文上限负责收口。
MAX_OUTPUT_TOKENS: int | None = None

_BRIEF_CACHE: dict[str, str] = {}
ACTION_PHASES = ("起始", "过程", "接触", "顶点", "结果", "反应", "出口")
EXIT_FRAME_KEYS = ("characters", "hands", "props", "light", "axis", "unfinished_action")

_FANTASY_ACTION_WORDS = (
    "法术", "灵力", "剑气", "剑阵", "法阵", "法相", "雷劫", "御剑", "结印", "妖", "魔", "仙", "神力", "大招",
)
_COMBAT_WORDS = (
    "打斗", "交手", "攻击", "格挡", "闪避", "追杀", "追逐", "搏斗", "挥拳", "踢", "斩", "劈", "刺", "砍", "撞击", "爆炸",
)


def _section(text: str, start: str, end: str = "", limit: int = 12000) -> str:
    pos = text.find(start)
    if pos < 0:
        return ""
    tail = text[pos:]
    if end:
        stop = tail.find(end, len(start))
        if stop > 0:
            tail = tail[:stop]
    return tail[:limit].strip()


def _scene_route(beats: list[Any]) -> str:
    text = "\n".join(
        f"{getattr(beat, 'action', '')} {getattr(beat, 'stage_note', '')} {getattr(beat, 'dialogue', '')}"
        for beat in beats
    )
    if any(word in text for word in _FANTASY_ACTION_WORDS):
        return "fantasy_combat"
    if any(word in text for word in _COMBAT_WORDS):
        return "combat"
    return "drama"


def _keyword_brief(
    text: str,
    *,
    heading: str,
    terms: tuple[str, ...],
    limit: int,
) -> str:
    """从已安装技能原文中编译本任务真正执行的条款。

    技能文件包含流程说明、历史、人工交付模板和多类产物的区分；
    自动分镜调用只需其中的导演、连续性与故事板硬条款。
    """
    selected: list[str] = [heading]
    seen: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(">"):
            continue
        if not any(term in line for term in terms) or line in seen:
            continue
        candidate = "\n".join([*selected, line])
        if len(candidate) > limit:
            continue
        selected.append(line)
        seen.add(line)
    return "\n".join(selected)


def _route_panel_minimum(route: str) -> int:
    return 8 if route == "fantasy_combat" else 6 if route == "combat" else 4


def build_skill_brief(route: str = "drama") -> str:
    """读取已安装的系统技能原文，避免代码内再造一套分镜标准。"""
    if route in _BRIEF_CACHE:
        return _BRIEF_CACHE[route]

    root = Path(settings.skills_root) / SKILL_NAME
    try:
        skill = (root / "SKILL.md").read_text(encoding="utf-8")
    except OSError as exc:
        raise ValidationError(
            "漫剧老李分镜技能未安装完整，不能生成正式分镜",
            code="storyboard_skill_missing",
            detail=str(exc),
            hint="检查 backend/data/skills/sd-storyboard-engine 及 references",
        ) from exc

    # 仍从已安装的老李技能原文取条款，但只编译这次调用会执行的
    # 导演、连续性和故事板规则。JSON 字段、交付说明和示例由数据合同负责。
    parts = [
        _keyword_brief(
            _section(skill, "## 四、工作流程", "## 五、"),
            heading="## 四、工作流程",
            terms=("场景空间类型", "情绪节奏曲线", "人物数量和空间关系", "场景锚点", "轴线", "台词清点", "镜头经济性", "表演三要素"),
            limit=1150,
        ),
        _keyword_brief(
            _section(skill, "## 六、高频铁律速查", "## 七、故事板图"),
            heading="## 六、高频铁律速查",
            terms=("锚点名称", "180°轴线", "相邻镜头衔接", "表演克制", "每句台词必挂", "重音字", "台词零擅删", "严禁BGM"),
            limit=1050,
        ),
        _keyword_brief(
            _section(skill, "## 七、故事板图", "## 八、"),
            heading="## 七、故事板图",
            terms=("每段一张", "七态动作相位", "出口帧 =", "CLEAN_GRID", "面板边界", "不得新造内容", "干净版不得"),
            limit=850,
        ),
    ]
    route_skill = ""
    route_name = {"combat": "sd-combat-engine", "fantasy_combat": "sd-xuanhuan-engine"}.get(route)
    if route_name:
        route_path = Path(settings.skills_root) / route_name / "SKILL.md"
        try:
            route_text = route_path.read_text(encoding="utf-8")
            route_skill = _keyword_brief(
                route_text,
                heading=f"## {route_name} 路由条款",
                terms=("一镜一动一反馈", "攻防", "终结", "运镜锁", "轴线", "动作动力链", "受力反馈"),
                limit=1000,
            )
        except OSError as exc:
            raise ValidationError(
                f"漫剧老李子技能 {route_name} 未安装完整",
                code="storyboard_route_skill_missing",
                detail=str(exc),
            ) from exc
    brief = "\n\n".join(x for x in [*parts, route_skill] if x)[:MAX_SKILL_BRIEF_CHARS]
    _BRIEF_CACHE[route] = brief
    return brief


def _repair_missing_json_commas(text: str, *, limit: int = 12) -> tuple[str, list[int]]:
    """修复模型长 JSON 中常见的漏逗号与 ``]``/``}`` 误写。

    只响应 ``Expecting ',' delimiter``；括号替换必须与当前词法容器严格匹配。
    修复后仍由标准 ``json.loads`` 完整验证，绝不绕过后续分镜合同。
    """

    def container_stack(value: str, stop: int) -> list[str]:
        stack: list[str] = []
        in_string = False
        escaped = False
        pairs = {"}": "{", "]": "["}
        for char in value[:stop]:
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char in "[{":
                stack.append(char)
            elif char in "]}":
                if not stack or stack[-1] != pairs[char]:
                    return []
                stack.pop()
        return stack

    candidate = re.sub(r",\s*([}\]])", r"\1", text)
    repaired_at: list[int] = []
    for _ in range(limit):
        try:
            json.loads(candidate)
            return candidate, repaired_at
        except json.JSONDecodeError as exc:
            if exc.msg != "Expecting ',' delimiter" or exc.pos >= len(candidate):
                return candidate, []
            token = candidate[exc.pos]
            if token in "]}":
                stack = container_stack(candidate, exc.pos)
                if stack:
                    expected = "}" if stack[-1] == "{" else "]"
                    if token != expected:
                        target = "[" if token == "]" else "{"
                        following = exc.pos + 1
                        while following < len(candidate) and candidate[following].isspace():
                            following += 1
                        if following < len(candidate) and candidate[following] == ",":
                            # A comma means the next member still belongs to
                            # the current container: this closer itself was
                            # mistyped (``}`` instead of ``]`` or vice versa).
                            candidate = candidate[: exc.pos] + expected + candidate[exc.pos + 1 :]
                        elif target in stack:
                            # The model often emits a valid outer closer while
                            # forgetting one or more inner closers, for example
                            # ``... exit_frame }} ] }`` with the segment ``}``
                            # missing. Keep the outer token and close only the
                            # containers nested inside its matching opener.
                            target_index = len(stack) - 1 - stack[::-1].index(target)
                            missing = "".join(
                                "}" if opener == "{" else "]"
                                for opener in reversed(stack[target_index + 1 :])
                            )
                            candidate = candidate[: exc.pos] + missing + candidate[exc.pos :]
                        else:
                            candidate = candidate[: exc.pos] + expected + candidate[exc.pos + 1 :]
                        repaired_at.append(exc.pos)
                        continue
            if token not in {'"', "{", "["}:
                return candidate, []
            previous = exc.pos - 1
            while previous >= 0 and candidate[previous].isspace():
                previous -= 1
            if previous < 0 or candidate[previous] not in {'"', "}", "]"}:
                return candidate, []
            candidate = candidate[: exc.pos] + "," + candidate[exc.pos :]
            repaired_at.append(exc.pos)
    return candidate, []


def _json_object_with_repairs(raw: str) -> tuple[dict[str, Any], list[int]]:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("回复里没有 JSON 对象")
    payload = text[start : end + 1]
    try:
        value = json.loads(payload)
        repairs: list[int] = []
    except json.JSONDecodeError as original:
        repaired, repairs = _repair_missing_json_commas(payload)
        if not repairs:
            context = payload[max(0, original.pos - 80) : original.pos + 80]
            raise ValueError(
                f"JSON 输出语法错误：{original.msg}（第 {original.lineno} 行第 "
                f"{original.colno} 列）；附近内容：{context!r}"
            ) from original
        value = json.loads(repaired)
    if not isinstance(value, dict):
        raise ValueError("顶层必须是 JSON 对象")
    return value, repairs


def _json_object(raw: str) -> dict[str, Any]:
    value, _ = _json_object_with_repairs(raw)
    return value


def _close_truncated_json(raw: str) -> tuple[str, int]:
    """仅当模型在一个完整 JSON 值之后到达输出上限时补齐尾部结构。

    若输出停在字符串中或括号已错位，不猜测业务内容，交给合同失败处理。
    """
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    if start < 0:
        return raw, 0
    payload = text[start:]
    stack: list[str] = []
    in_string = False
    escaped = False
    pairs = {"}": "{", "]": "["}
    for char in payload:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "[{":
            stack.append(char)
        elif char in "]}":
            if not stack or stack[-1] != pairs[char]:
                return raw, 0
            stack.pop()
    if in_string or not stack:
        return raw, 0
    suffix = "".join("}" if char == "{" else "]" for char in reversed(stack))
    return payload + suffix, len(stack)


def _text(value: Any, limit: int = 4000) -> str:
    return str(value or "").strip()[:limit]


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _panel_camera(shot: dict[str, Any]) -> str:
    """面板的机位字符由已验收的文字分镜编译，不再让模型重复输出。"""
    return " / ".join(
        value
        for value in (
            _text(shot.get("shot_size"), 32),
            _text(shot.get("camera_view"), 32),
            _text(shot.get("camera_move"), 32),
        )
        if value
    )


def _panel_shot_ref(value: Any, *, shot_count: int, shot_offset: int) -> int:
    """接受段内镜号，也兼容模型偶尔输出的全场累计镜号。"""
    ref = _int(value)
    if 1 <= ref <= shot_count:
        return ref
    if shot_offset < ref <= shot_offset + shot_count:
        return ref - shot_offset
    return 0


def _compile_clean_grid_prompt(
    *,
    layout: str,
    panels: list[dict[str, Any]],
) -> str:
    """把已验收的动作相位编译成稳定的 CLEAN_GRID 生图提示词。

    面板内容仍由老李分镜模型设计；系统只组装版式、机位和负向约束，
    避免模型在 JSON 内把同一信息再写一遍。
    """
    cells: list[str] = []
    assets: list[str] = []
    for panel in panels:
        refs = [_text(item, 80) for item in panel.get("asset_refs") or [] if _text(item, 80)]
        for ref in refs:
            if ref not in assets:
                assets.append(ref)
        cells.append(
            f"{panel['panel_id']}[{panel['phase']}] {panel['camera']}："
            f"{_text(panel.get('description'), 800)}；"
            f"站位与视线：{_text(panel.get('blocking_and_gaze'), 500)}"
        )
    return (
        f"竖屏漫剧动作相位故事板，{layout or str(len(panels)) + '格'} CLEAN_GRID，"
        f"各格按顺序展示同一段连续动作。"
        + " | ".join(cells)
        + (f"。统一绑定资产：{'、'.join(assets)}" if assets else "")
        + "。人物外观、服装、场景空间、道具、光线和轴线连续；"
        "面板边界清晰；全图无文字、无字幕、无箭头、无水印、无界面标注。"
    )[:7000]


def bind_storyboard_scene_asset(
    storyboard: dict[str, Any], scene_asset_ref: str
) -> dict[str, Any]:
    """Bind every panel to the one canonical scene asset for its script scene.

    A model may describe zones such as ``牌桌北侧`` as ``图SCN-*`` references.
    Those are blocking details, not standalone assets. Keeping them as references
    makes the image/video pipeline look for files that do not exist.
    """
    bound = dict(storyboard)
    canonical = _text(scene_asset_ref, 160)
    panels: list[dict[str, Any]] = []
    for raw_panel in storyboard.get("panels") or []:
        if not isinstance(raw_panel, dict):
            continue
        panel = dict(raw_panel)
        refs = [_text(item, 160) for item in panel.get("asset_refs") or []]
        refs = [
            ref
            for ref in refs
            if ref and not re.match(r"^(?:图)?@?SCN(?:[-:：]|$)", ref, flags=re.I)
        ]
        if canonical and canonical not in refs:
            refs.append(canonical)
        panel["asset_refs"] = refs
        panels.append(panel)
    bound["panels"] = panels
    bound["panel_count"] = len(panels)
    bound["clean_grid_prompt"] = _compile_clean_grid_prompt(
        layout=_text(bound.get("layout"), 32),
        panels=panels,
    )
    return bound


def _duration_plan(source_duration_s: int) -> list[int]:
    """把剧本时长换成 H3 可提交的段长，优先精确、少段且均衡。"""
    source = max(1, int(source_duration_s or 0))
    tolerance = max(2, round(source * 0.1))
    candidates: list[tuple[tuple[int, int, int, int], list[int]]] = []
    for total in range(max(4, source - tolerance), source + tolerance + 1):
        minimum_count = max(1, (total + MAX_SEGMENT_SECONDS - 1) // MAX_SEGMENT_SECONDS)
        maximum_count = max(minimum_count, (total + min(H3_DURATIONS) - 1) // min(H3_DURATIONS))
        for count in range(minimum_count, maximum_count + 1):
            matches = [
                combo
                for combo in combinations_with_replacement(H3_DURATIONS, count)
                if sum(combo) == total
            ]
            if not matches:
                continue
            combo = min(
                matches,
                key=lambda item: (
                    max(item) - min(item),
                    sum(abs(value * count - total) for value in item),
                    item,
                ),
            )
            plan = list(reversed(combo))
            candidates.append(
                (
                    (abs(total - source), count, max(combo) - min(combo), -total),
                    plan,
                )
            )
            break
    if not candidates:
        return [min(H3_DURATIONS, key=lambda value: abs(value - source))]
    return min(candidates, key=lambda item: item[0])[1]


def _rebalance_shot_durations(shots: list[Any], target_s: int) -> bool:
    """保持模型给出的相对节奏，把整数镜长校正到指定 H3 段长。"""
    if not shots or any(not isinstance(shot, dict) for shot in shots):
        return False
    if len(shots) > target_s:
        return False
    weights = [max(1, _int(shot.get("duration_s"), 1)) for shot in shots]
    remaining = target_s - len(shots)
    weight_total = sum(weights)
    quotas = [remaining * weight / weight_total for weight in weights]
    extras = [int(value) for value in quotas]
    leftover = remaining - sum(extras)
    order = sorted(
        range(len(shots)),
        key=lambda index: (quotas[index] - extras[index], weights[index], -index),
        reverse=True,
    )
    for index in order[:leftover]:
        extras[index] += 1
    for shot, extra in zip(shots, extras, strict=True):
        shot["duration_s"] = 1 + extra
    return True


def _apply_duration_plan(value: dict[str, Any], plan: list[int]) -> list[dict[str, Any]]:
    """修复纯工程性的镜长误差；不改变镜头、节拍、台词或故事板内容。"""
    segments = value.get("segments")
    if not isinstance(segments, list) or len(segments) != len(plan):
        return []
    repairs: list[dict[str, Any]] = []
    for segment_no, (segment, target_s) in enumerate(zip(segments, plan, strict=True), start=1):
        if not isinstance(segment, dict):
            return []
        shots = segment.get("shots")
        if not isinstance(shots, list):
            return []
        before = sum(_int(shot.get("duration_s")) for shot in shots if isinstance(shot, dict))
        if before == target_s:
            continue
        if not _rebalance_shot_durations(shots, target_s):
            return []
        repairs.append({"segment_no": segment_no, "before_s": before, "after_s": target_s})
    return repairs


_BLACKOUT_CUE_RE = re.compile(r"纯黑|全黑|黑场|暗转至全黑")
_FINAL_BLACKOUT_RE = re.compile(
    r"最后\s*0\.(?:[1-6])\s*秒.{0,24}(?:纯黑|全黑|黑场)|"
    r"(?:纯黑|全黑|黑场).{0,24}最后\s*0\.(?:[1-6])\s*秒"
)
_VISIBLE_AFTER_BLACKOUT_RE = re.compile(
    r"(?:灰尘|人物|剪影|身体|脸|手|账本|道具|光线|影子).{0,40}"
    r"(?:出现|扬起|落下|移动|可见|看见|显现|停留)"
)
_VISIBLE_AXIS_CROSSING_RE = re.compile(
    r"过轴|越轴|跨轴|穿过主轴|跨越主轴|正轴镜头|中性镜头|沿轴移动|"
    r"摄影机绕(?:到|至|过)|摄影机环绕"
)


def _validate_blackout_shots(shots: list[dict[str, Any]], segment_no: int) -> None:
    """黑场是收尾声画点，不能吞掉动作或继续承载可见事件。"""
    for index, shot in enumerate(shots):
        action = str(shot.get("action") or "")
        cue = _BLACKOUT_CUE_RE.search(action)
        if not cue:
            continue
        shot_no = int(shot.get("shot_no") or index + 1)
        if index != len(shots) - 1:
            raise ValueError(f"段{segment_no} 镜头{shot_no} 过早进入黑场；黑场只能是本段最后落点")
        if not _FINAL_BLACKOUT_RE.search(action):
            raise ValueError(
                f"段{segment_no} 镜头{shot_no} 未限定黑场长度；必须把黑场写成最后 0.1~0.6 秒，"
                "其余时长保留可读动作"
            )
        if _VISIBLE_AFTER_BLACKOUT_RE.search(action[cue.end() :]):
            raise ValueError(f"段{segment_no} 镜头{shot_no} 在纯黑后仍安排可见事件，声画逻辑冲突")


def _validate_and_normalize(
    value: dict[str, Any],
    *,
    beat_numbers: list[int],
    source_dialogues: list[str],
    source_duration_s: int,
    scene_id: str,
    locks: dict[str, Any],
    duration_plan: list[int] | None = None,
    route: str = "drama",
    scene_asset_ref: str = "",
) -> list[dict[str, Any]]:
    """校验技能产物并转换为 ``upsert_segment`` 的输入。"""
    raw_segments = value.get("segments")
    if not isinstance(raw_segments, list) or not raw_segments:
        raise ValueError("segments 必须是非空数组")
    if duration_plan and len(raw_segments) != len(duration_plan):
        raise ValueError(
            f"本场必须生成 {len(duration_plan)} 段，段长依次为 {duration_plan} 秒；"
            f"当前返回 {len(raw_segments)} 段"
        )

    scene_plan = value.get("scene_plan") if isinstance(value.get("scene_plan"), dict) else {}
    expected = sorted(beat_numbers)
    covered: list[int] = []
    payloads: list[dict[str, Any]] = []
    output_dialogues: list[str] = []
    previous_exit: dict[str, Any] | None = None
    previous_camera_side = ""
    shot_offset = 0

    for segment_no, raw_seg in enumerate(raw_segments, start=1):
        if not isinstance(raw_seg, dict):
            raise ValueError(f"段{segment_no} 不是对象")
        raw_shots = raw_seg.get("shots")
        if not isinstance(raw_shots, list) or not raw_shots:
            raise ValueError(f"段{segment_no} 没有 shots")

        shots: list[dict[str, Any]] = []
        camera_contract: list[dict[str, Any]] = []
        segment_beats: list[int] = []
        duration = 0
        for shot_no, raw_shot in enumerate(raw_shots, start=1):
            if not isinstance(raw_shot, dict):
                raise ValueError(f"段{segment_no} 镜头{shot_no} 不是对象")
            beat_start = _int(raw_shot.get("beat_start"))
            beat_end = _int(raw_shot.get("beat_end"), beat_start)
            if beat_start <= 0 or beat_end < beat_start:
                raise ValueError(f"段{segment_no} 镜头{shot_no} 的节拍区间无效")
            segment_beats.extend(range(beat_start, beat_end + 1))

            seconds = _int(raw_shot.get("duration_s"))
            if seconds <= 0 or seconds > MAX_SEGMENT_SECONDS:
                raise ValueError(f"段{segment_no} 镜头{shot_no} 时长必须为 1~15 秒整数")
            duration += seconds

            size = _text(raw_shot.get("shot_size"), 32)
            view = _text(raw_shot.get("camera_view"), 32)
            move = _text(raw_shot.get("camera_move"), 32)
            if size not in camera_rules.SHOT_SIZE:
                raise ValueError(f"段{segment_no} 镜头{shot_no} 景别「{size}」不合法")
            if view not in camera_rules.CAMERA_VIEW:
                raise ValueError(f"段{segment_no} 镜头{shot_no} 视角「{view}」不合法")
            if move not in camera_rules.CAMERA_MOVE:
                raise ValueError(f"段{segment_no} 镜头{shot_no} 运镜「{move}」不合法")

            action = _text(raw_shot.get("action"))
            narrative = _text(raw_shot.get("narrative_function"), 500)
            expression = _text(raw_shot.get("expression"), 500)
            state_before = _text(raw_shot.get("state_before"), 500)
            state_after = _text(raw_shot.get("state_after"), 500)
            dialogue = _text(raw_shot.get("dialogue"))
            if dialogue:
                output_dialogues.append(dialogue)
            if not narrative or not action or not expression:
                raise ValueError(
                    f"段{segment_no} 镜头{shot_no} 缺少叙事功能、可见动作或具体表情"
                )
            if not state_before or not state_after:
                raise ValueError(f"段{segment_no} 镜头{shot_no} 缺少状态前→后")
            if dialogue and not _text(raw_shot.get("emphasis"), 64):
                raise ValueError(f"段{segment_no} 镜头{shot_no} 有台词但没有重音")

            camera_position = _text(raw_shot.get("camera_position"), 240)
            camera_side = _text(raw_shot.get("camera_side"), 160)
            screen_direction = _text(raw_shot.get("screen_direction"), 160)
            background_anchor = _text(raw_shot.get("background_anchor"), 240)
            if not all((camera_position, camera_side, screen_direction, background_anchor)):
                raise ValueError(
                    f"段{segment_no} 镜头{shot_no} 缺少摄影机位置、主轴侧、屏幕方向或背景锚点"
                )
            if camera_side not in {"主轴A侧", "主轴B侧"}:
                raise ValueError(
                    f"段{segment_no} 镜头{shot_no} 的 camera_side 必须是“主轴A侧”或“主轴B侧”"
                )
            if previous_camera_side and camera_side != previous_camera_side:
                crossing_evidence = " ".join((camera_position, move, action))
                if not _VISIBLE_AXIS_CROSSING_RE.search(crossing_evidence):
                    raise ValueError(
                        f"段{segment_no} 镜头{shot_no} 从“{previous_camera_side}”切到“{camera_side}”但没有可见过轴过程；"
                        "连续覆盖应保持同一主轴侧，确需换侧时请写明正轴重建或摄影机过轴路径"
                    )
            previous_camera_side = camera_side

            shots.append(
                {
                    "shot_no": shot_no,
                    "beat_start": beat_start,
                    "beat_end": beat_end,
                    "duration_s": seconds,
                    "shot_size": size,
                    "camera_view": view,
                    "camera_move": move,
                    "anchor_character": _text(raw_shot.get("anchor_character"), 64),
                    "narrative_function": narrative,
                    "expression": expression,
                    "emphasis": _text(raw_shot.get("emphasis"), 64),
                    "state_before": state_before,
                    "state_after": state_after,
                    "action": action,
                    "dialogue": dialogue,
                    "tone": _text(raw_shot.get("tone"), 32),
                    "sound": _text(raw_shot.get("sound")),
                    "light": _text(raw_shot.get("light")),
                }
            )
            camera_contract.append(
                {
                    "shot_no": shot_no,
                    "axis": _text(scene_plan.get("axis"), 300),
                    "camera_position": camera_position,
                    "camera_side": camera_side,
                    "screen_direction": screen_direction,
                    "background_anchor": background_anchor,
                }
            )

        if duration > MAX_SEGMENT_SECONDS:
            raise ValueError(f"段{segment_no} 共 {duration} 秒，超过 H3 15 秒上限")
        if duration_plan and duration != duration_plan[segment_no - 1]:
            raise ValueError(
                f"段{segment_no} 必须为 {duration_plan[segment_no - 1]} 秒，当前为 {duration} 秒"
            )
        if duration not in H3_DURATIONS:
            raise ValueError(
                f"段{segment_no} 共 {duration} 秒，不是 H3 可提交时长；"
                f"只能取 {'/'.join(str(value) for value in H3_DURATIONS)} 秒"
            )
        _validate_blackout_shots(shots, segment_no)
        if len(segment_beats) != len(set(segment_beats)):
            raise ValueError(f"段{segment_no} 内有节拍被多个镜头重复认领")
        camera_issues = camera_rules.validate_shots(shots, duration)
        camera_fails = [item.message for item in camera_issues if item.severity == "fail"]
        if camera_fails:
            raise ValueError(f"段{segment_no} 机位质检失败：{'；'.join(camera_fails)}")
        covered.extend(segment_beats)

        raw_storyboard = raw_seg.get("storyboard")
        if not isinstance(raw_storyboard, dict):
            raise ValueError(f"段{segment_no} 缺少 storyboard 面板链")
        storyboard = dict(raw_storyboard)
        panels = storyboard.get("panels")
        panel_minimum = _route_panel_minimum(route)
        if not isinstance(panels, list) or len(panels) < panel_minimum:
            label = "玄幻重场" if route == "fantasy_combat" else "打戏" if route == "combat" else "文戏"
            raise ValueError(f"段{segment_no} 的{label}故事板至少要 {panel_minimum} 格")
        phases = [_text(p.get("phase"), 16) for p in panels if isinstance(p, dict)]
        if len(phases) != len(panels) or phases[0] != "起始" or phases[-1] != "出口":
            raise ValueError(f"段{segment_no} 面板链必须从「起始」到「出口」")
        invalid_phases = [phase for phase in phases if phase not in ACTION_PHASES]
        if invalid_phases:
            raise ValueError(f"段{segment_no} 含非法动作相位：{invalid_phases}")
        # panel_count、panel_id 和 camera 都能由顺序与已验收镜头确定生成，
        # 属于工程字段，不应占用模型输出 token。
        storyboard["panel_count"] = len(panels)
        for panel_no, panel in enumerate(panels, start=1):
            if not isinstance(panel, dict):
                raise ValueError(f"段{segment_no} 面板{panel_no} 不是对象")
            required = ("phase", "shot_no", "description", "blocking_and_gaze", "asset_refs")
            if any(not panel.get(key) for key in required):
                raise ValueError(f"段{segment_no} 面板{panel_no} 缺少动作相位、镜头信息、站位或资产引用")
            expected_panel_id = f"段{segment_no}-P{panel_no}"
            panel["panel_id"] = expected_panel_id
            raw_shot_ref = _int(panel.get("shot_no"))
            shot_ref = _panel_shot_ref(
                raw_shot_ref,
                shot_count=len(shots),
                shot_offset=shot_offset,
            )
            if shot_ref <= 0:
                raise ValueError(
                    f"段{segment_no} 面板{panel_no} 引用了不存在的镜头 {raw_shot_ref}"
                )
            panel["shot_no"] = shot_ref
            if not isinstance(panel.get("asset_refs"), list):
                raise ValueError(f"段{segment_no} 面板{panel_no} 的资产引用必须是数组")
            panel["camera"] = _panel_camera(shots[shot_ref - 1])
        storyboard = bind_storyboard_scene_asset(storyboard, scene_asset_ref)
        panels = storyboard["panels"]
        clean_prompt = _text(storyboard.get("clean_grid_prompt"), 7000)
        # “画面无字”与“无文字”语义相同，不值得让模型整场重写。平台统一补齐
        # 生图负向约束，保证下游拿到的提示词使用固定口径。
        if "无文字" not in clean_prompt:
            clean_prompt += "；全图无文字、无字幕、无箭头、无水印、无界面标注"
        storyboard["clean_grid_prompt"] = clean_prompt
        exit_frame = storyboard.get("exit_frame")
        if not isinstance(exit_frame, dict):
            raise ValueError(f"段{segment_no} 缺少出口帧六项")
        if any(not _text(exit_frame.get(key), 500) for key in EXIT_FRAME_KEYS):
            raise ValueError(f"段{segment_no} 的出口帧六项未写全")

        entrance = storyboard.get("entrance_frame")
        if previous_exit is not None:
            # 段缝是确定性工程继承：直接复制上一段出口，从数据层
            # 消除“模型要求自己逐字重写”导致的不一致与 token 浪费。
            entrance = dict(previous_exit)
            storyboard["entrance_frame"] = entrance
        elif not isinstance(entrance, dict) or any(
            not _text(entrance.get(key), 500) for key in EXIT_FRAME_KEYS
        ):
            raise ValueError(f"段{segment_no} 的入口帧六项未写全")

        p3_checklist = (
            f"故事板图：段{segment_no} ✅ {len(panels)}格({storyboard.get('layout')})"
        )
        previs_prompt = (
            f"P4.5 PREVIS｜段{segment_no}｜{storyboard.get('layout')}｜"
            + " → ".join(
                f"{panel.get('panel_id')}[{panel.get('phase')}] {panel.get('camera')}：{panel.get('description')}"
                for panel in panels
            )
            + "。仅供预演沟通，不作为视频参考素材。"
        )
        payloads.append(
            {
                "scene_id": scene_id,
                "segment_no": segment_no,
                "beat_start": min(segment_beats),
                "beat_end": max(segment_beats),
                "target_duration_s": duration,
                "splice_mode": _text(locks.get("splice_mode"), 32) or "creative",
                "model": _text(locks.get("model_version"), 32),
                "ratio": _text(locks.get("aspect_ratio"), 16) or "9:16",
                "shots": shots,
                "seven_seg": {
                    "skill": SKILL_NAME,
                    "skill_version": SKILL_VERSION,
                    "material_mode": "M1",
                    "storyboard_route": route,
                    "space_type": _text(scene_plan.get("space_type"), 64),
                    "dramatic_goal": _text(scene_plan.get("dramatic_goal")),
                    "axis": _text(scene_plan.get("axis")),
                    "blocking": _text(scene_plan.get("blocking")),
                    "camera_contract": camera_contract,
                    "sound_design": _text(scene_plan.get("sound_design")),
                    "color_plan": _text(scene_plan.get("color_plan")),
                    "storyboard": storyboard,
                    "clean_grid_prompt": clean_prompt,
                    "entrance_frame": entrance if isinstance(entrance, dict) else {},
                    "exit_frame": exit_frame,
                    "previous_exit_frame": previous_exit or {},
                    "p3_checklist": p3_checklist,
                    "p45_previs_prompt": previs_prompt,
                },
            }
        )
        previous_exit = exit_frame
        shot_offset += len(shots)

    if sorted(covered) != expected or len(covered) != len(expected):
        missing = sorted(set(expected) - set(covered))
        duplicate = sorted({n for n in covered if covered.count(n) > 1})
        extra = sorted(set(covered) - set(expected))
        raise ValueError(f"节拍覆盖不完整：缺少{missing}，重复{duplicate}，越界{extra}")
    joined_dialogue = "\n".join(output_dialogues)
    missing_dialogues = [line for line in source_dialogues if line.strip() and line.strip() not in joined_dialogue]
    if missing_dialogues:
        raise ValueError(f"原剧本台词未逐字承接：{missing_dialogues[:3]}")
    actual_duration = sum(int(payload["target_duration_s"]) for payload in payloads)
    tolerance = max(2, round(source_duration_s * 0.1))
    if source_duration_s > 0 and abs(actual_duration - source_duration_s) > tolerance:
        raise ValueError(
            f"全场镜头共 {actual_duration} 秒，与剧本节拍 {source_duration_s} 秒偏差超过 {tolerance} 秒"
        )
    return payloads


def _source_payload(project: Any, episode: Any, scene: Any, beats: list[Any]) -> str:
    locks = project.locks_json or {}
    source = {
        "project": {
            "name": project.name,
            "story_summary": project.story_summary,
            "style_lock": locks.get("style_lock"),
            "aspect_ratio": locks.get("aspect_ratio"),
            "model_version": locks.get("model_version"),
            "splice_mode": locks.get("splice_mode"),
        },
        "episode": {
            "episode_no": episode.episode_no,
            "title": episode.title,
            "logline": episode.logline,
        },
        "scene": {
            "scene_no": scene.scene_no,
            "location": scene.location,
            "asset_location": scene.asset_location or scene.location,
            "asset_zone": scene.asset_zone,
            "asset_description": scene.asset_description,
            "time_of_day": scene.time_of_day,
            "int_ext": scene.int_ext,
            "dramatic_goal": scene.dramatic_goal,
            "power_geometry": scene.power_geometry,
            "characters": scene.characters_json or [],
            "background_anchors": scene.bg_anchor_json or [],
        },
        "beats": [
            {
                "beat_no": b.beat_no,
                "kind": b.kind,
                "characters": b.characters_json or [],
                "dialogue": b.dialogue,
                "action": b.action,
                "stage_note": b.stage_note,
                "tone": b.tone,
                "est_seconds": b.est_seconds,
            }
            for b in beats
        ],
    }
    return json.dumps(source, ensure_ascii=False, separators=(",", ":"))


def _system_prompt(route: str) -> str:
    return f"""你是漫剧老李 V{SKILL_VERSION} 总控下的分镜执行器。下面的技能原文是唯一创作标准：

{build_skill_brief(route)}

本应用负责 H3 投喂，因此在完整文字分镜设计之后，还要把镜头归入不超过 15 秒的生成段。
生成段边界不是剪辑点；故事板面板是动作相位，也不是剪辑点。
不得机械一拍一镜。一次镜头可承接连续节拍，只有叙事、关系、视线、动作或情绪需要时才切镜。
不得删改任何原剧本台词。每个镜头必须同时有 narrative_function、具体可见 action、具体 expression。
只输出严格 JSON，不要 Markdown，不要解释。"""


def _user_prompt(
    project: Any,
    episode: Any,
    scene: Any,
    beats: list[Any],
    duration_plan: list[int],
    route: str,
) -> str:
    return f"""请按漫剧老李技能为这一场设计完整文字分镜、H3 生成段和逐段故事板面板链。

源数据：
{_source_payload(project, episode, scene, beats)}

硬性数据合同：
1. 所有 beat_no 必须按原顺序被且仅被一个镜头认领，允许一个镜头覆盖连续多个节拍；禁止一拍一镜式机械拆分。
2. 所有原台词逐字进入某个镜头的 dialogue，不得概括、删减或改写。
3. 每镜 duration_s 为 1~15 秒整数；每个生成段镜头时长合计必须为 4~15 秒整数，绝不超过 15 秒；全场合计应贴合源节拍 est_seconds。
4. 枚举只能取：shot_size={json.dumps(camera_rules.SHOT_SIZE, ensure_ascii=False)}；camera_view={json.dumps(camera_rules.CAMERA_VIEW, ensure_ascii=False)}；camera_move={json.dumps(camera_rules.CAMERA_MOVE, ensure_ascii=False)}。
5. 每镜必须写 narrative_function、action、expression、anchor_character、状态前后、光影、色调、声音；有台词必须写 emphasis 重音。
   同时写 camera_position（摄影机相对人物和固定地标的位置）、camera_side（只可写“主轴A侧”或“主轴B侧”）、screen_direction（主体在画面中的运动/视线方向）、background_anchor（主体身后稳定可辨的场景地标）。连续覆盖默认保持同一主轴侧；若有意从 A 侧换到 B 侧，必须在动作与机位路径里写出可见过轴过程或正轴重建镜头。
6. 每段 storyboard 至少 4 格，起始→过程→反应→出口；复杂动作按七态增加。出口帧写全人物、手位、道具状态、光影、轴线、未完成动作。
7. 你只需设计每格的动作相位、所属镜头、画面、站位/视线和资产引用。panel_count、panel_id、camera 和 clean_grid_prompt 由系统根据正式分镜编译，禁止输出这些重复字段。
8. 本场路由为 {route}；故事板格数下限为 {_route_panel_minimum(route)}，起始格到出口格之间保持动作、站位、视线与道具状态连续。
9. 只有第 1 段需写 entrance_frame 六项；后续段禁止输出 entrance_frame，系统会把上一段 exit_frame 逐字复制为入口帧。
10. 黑场只能作为本段最后 0.1~0.6 秒的收尾声画点，必须写明准确时长；黑场前完成所有可见动作，纯黑后只允许声音，禁止再写灰尘、剪影或人物等可见事件。

本场 H3 工程分段已经由系统计算完成：必须恰好输出 {len(duration_plan)} 段，按顺序每段总时长为
{json.dumps(duration_plan, ensure_ascii=False)} 秒，总计 {sum(duration_plan)} 秒。镜头内容和切点由你设计，但各段 shots 的 duration_s 相加必须严格等于对应段长。

JSON 结构：
{{
  "scene_plan": {{"space_type":"S1-S4/O1-O2/X", "dramatic_goal":"", "axis":"", "blocking":"", "sound_design":"", "color_plan":""}},
  "segments": [{{
    "shots": [{{"beat_start":1,"beat_end":2,"duration_s":5,"shot_size":"中景","camera_view":"斜角30-60°","camera_move":"固定","camera_position":"摄影机位于牌桌东南侧，朝向主角与门口","camera_side":"主轴A侧","screen_direction":"主角视线由画面左侧转向右侧门口","background_anchor":"主角身后固定可见茶柜与门框","anchor_character":"角色名","narrative_function":"本镜推进的信息/关系/决策","action":"具体可见动作","expression":"具体面部肌肉/眼神/呼吸","state_before":"动作前人物与道具状态","state_after":"动作后人物与道具状态","dialogue":"原文台词或空串","emphasis":"重音或空串","tone":"","sound":"环境音/动作音/人声，不写BGM","light":"光源与色调"}}],
    "storyboard": {{
      "layout":"2×2",
      "panels":[{{"phase":"起始","shot_no":1,"description":"","blocking_and_gaze":"","asset_refs":["图CHR-待绑定","图SCN-待绑定"]}}],
      "entrance_frame":{{"characters":"","hands":"","props":"","light":"","axis":"","unfinished_action":""}},
      "exit_frame":{{"characters":"","hands":"","props":"","light":"","axis":"","unfinished_action":""}}
    }}
  }}]
}}"""


async def design_scene(
    session: Any,
    *,
    model: str | None,
    project: Any,
    episode: Any,
    scene: Any,
    beats: list[Any],
) -> list[dict[str, Any]]:
    """调用智能体模型设计一场；失败时携带具体合同错误修复一次。"""
    from app.domain.services import agent_service

    client = await agent_service._client_for(session, model)
    source_duration_s = sum(max(1, int(b.est_seconds or 0) or 2) for b in beats)
    duration_plan = _duration_plan(source_duration_s)
    route = _scene_route(beats)
    base_prompt = _user_prompt(project, episode, scene, beats, duration_plan, route)
    prompt = base_prompt
    last_error = ""
    for attempt in range(2):
        # 分镜 JSON 较长。非流式请求要等模型完整输出才回首字节，很容易在
        # 240 秒处被代理切断；流式读取会持续收到增量，同时日志能显示真实进度。
        chunks: list[str] = []
        finish_reason = ""
        async for event in client.stream(
            [
                {"role": "system", "content": _system_prompt(route)},
                {"role": "user", "content": prompt},
            ],
            temperature=0.45,
            max_tokens=MAX_OUTPUT_TOKENS,
            label=f"漫剧老李拆分镜 · 第{episode.episode_no}集第{scene.scene_no}场 · 第{attempt + 1}次",
        ):
            if event.kind == "text":
                chunks.append(event.text)
            elif event.kind == "done":
                finish_reason = event.finish_reason
        raw = "".join(chunks)
        parse_input, closed_count = (
            _close_truncated_json(raw) if finish_reason == "length" else (raw, 0)
        )
        try:
            parsed, json_repairs = _json_object_with_repairs(parse_input)
            if closed_count:
                from app.domain.services import activity_log

                activity_log.record(
                    "storyboard",
                    f"挽救被截断 JSON · 第{episode.episode_no}集第{scene.scene_no}场",
                    f"模型在完整字段后到达上限；本地补齐 {closed_count} 个尾部括号并继续正常门禁",
                    status="info",
                    meta={
                        "episode_no": episode.episode_no,
                        "scene_no": scene.scene_no,
                        "attempt": attempt + 1,
                        "finish_reason": finish_reason,
                        "closed_structures": closed_count,
                        "output_chars": len(raw),
                        "phase": "truncated_json_closed_locally",
                    },
                    project_id=project.id,
                )
            if json_repairs:
                from app.domain.services import activity_log

                activity_log.record(
                    "storyboard",
                    f"自动修复模型 JSON · 第{episode.episode_no}集第{scene.scene_no}场",
                    f"本地修复 {len(json_repairs)} 处 JSON 分隔符或括号，不追加模型调用",
                    status="info",
                    meta={
                        "episode_no": episode.episode_no,
                        "scene_no": scene.scene_no,
                        "attempt": attempt + 1,
                        "repair_count": len(json_repairs),
                        "phase": "json_repaired_locally",
                    },
                    project_id=project.id,
                )
            duration_repairs = _apply_duration_plan(parsed, duration_plan)
            if duration_repairs:
                from app.domain.services import activity_log

                activity_log.record(
                    "storyboard",
                    f"校正拆镜时长 · 第{episode.episode_no}集第{scene.scene_no}场",
                    "模型镜头内容已保留，系统按 H3 合法段长校正镜头秒数",
                    status="info",
                    meta={
                        "episode_no": episode.episode_no,
                        "scene_no": scene.scene_no,
                        "duration_plan": duration_plan,
                        "repairs": duration_repairs,
                        "phase": "duration_normalized",
                    },
                    project_id=project.id,
                )
            return _validate_and_normalize(
                parsed,
                beat_numbers=[int(b.beat_no) for b in beats],
                source_dialogues=[str(b.dialogue or "") for b in beats if str(b.dialogue or "").strip()],
                source_duration_s=source_duration_s,
                scene_id=scene.id,
                locks=project.locks_json or {},
                duration_plan=duration_plan,
                route=route,
                scene_asset_ref=(
                    f"图SCN-{str(scene.asset_location or scene.location or '').strip()}"
                    if str(scene.asset_location or scene.location or "").strip()
                    else ""
                ),
            )
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            if finish_reason == "length":
                limit_label = (
                    f"应用设置的 {MAX_OUTPUT_TOKENS} token"
                    if MAX_OUTPUT_TOKENS
                    else "模型供应商"
                )
                last_error = (
                    f"模型输出达到{limit_label}上限并被截断；"
                    f"截断位置尚未包含完整分镜合同（{last_error}）"
                )
                from app.domain.services import activity_log

                activity_log.record(
                    "storyboard",
                    f"拆镜输出被截断 · 第{episode.episode_no}集第{scene.scene_no}场",
                    f"{last_error}；已停止自动生成完整第二版，避免重复消耗",
                    status="fail",
                    meta={
                        "episode_no": episode.episode_no,
                        "scene_no": scene.scene_no,
                        "attempt": attempt + 1,
                        "max_tokens": MAX_OUTPUT_TOKENS,
                        "finish_reason": finish_reason,
                        "output_chars": len(raw),
                        "phase": "output_truncated",
                        "next_action": "已压缩输出合同；重试本场时不会再输出重复工程字段",
                    },
                    project_id=project.id,
                )
                break
            log.warning(
                "老李分镜合同校验失败 episode=%s scene=%s attempt=%s: %s",
                episode.episode_no,
                scene.scene_no,
                attempt + 1,
                last_error,
            )
            from app.domain.services import activity_log

            activity_log.record(
                "storyboard",
                f"拆镜门禁检查 · 第{episode.episode_no}集第{scene.scene_no}场 · 第{attempt + 1}版",
                last_error,
                status="info" if attempt == 0 else "fail",
                meta={
                    "episode_no": episode.episode_no,
                    "scene_no": scene.scene_no,
                    "attempt": attempt + 1,
                    "duration_plan": duration_plan,
                    "error": last_error,
                    "next_action": "自动生成修正版" if attempt == 0 else "本次停止并保留失败字段",
                    "phase": "contract_validation",
                },
                project_id=project.id,
            )
            prompt = (
                base_prompt
                + "\n\n上一版未通过合同校验："
                + last_error
                + "。请从源数据重新输出完整 JSON，修复该问题，不要解释。"
            )

    raise ValidationError(
        "漫剧老李分镜结果未通过结构与连续性验收，未写入项目",
        code="storyboard_skill_validation_failed",
        detail=last_error,
        hint=f"具体门禁：{last_error[:320]}。修复后再重试本场，避免重复消耗",
    )
