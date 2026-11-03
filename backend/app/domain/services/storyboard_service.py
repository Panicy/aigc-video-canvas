"""分镜服务：段 / 镜读写、节拍覆盖率、七段式编译、机位质检。"""

from __future__ import annotations

import math
import re
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domain import bg_anchors as bg_anchors_mod
from app.domain import camera_rules, seam_rules, seven_seg, splice_modes
from app.domain.models.asset import Asset
from app.domain.models.project import Project
from app.domain.models.script import ScriptBeat, ScriptEpisode, ScriptScene
from app.domain.models.storyboard import StoryboardSegment, StoryboardShot
from app.domain.services import asset_service, project_service, script_service, script_writer_service
from app.errors import NotFound, ValidationError

# MiniMax H3 单次生成上限。场次可由多个生成段组成。
MAX_SEGMENT_SECONDS = 15
H3_DURATIONS = tuple(range(4, 16))


def _prompt_signature(value: Any) -> str:
    """Compare the authored storyboard prompt with the prompt that produced an image."""
    return re.sub(r"\s+", "", str(value or "")).strip(" 。；;")


def _storyboard_video_safe(value: Any) -> bool:
    return not bool(
        re.search(
            r"全黑|纯黑|黑场|黑暗吞没|吞没一切|(?:full|solid|pure)\s+black|black(?:out|\s+screen)",
            str(value or ""),
            flags=re.I,
        )
    )


def _scene_asset_key(scene: ScriptScene | None) -> str:
    """Return the authored scene header used by subject anchors and assets."""
    if scene is None:
        return ""
    return str(scene.location or scene.asset_location or "").strip()


def _scene_anchor_key(scene: ScriptScene | None) -> str:
    """Return the shared setting asset key for the authored scene.

    ``location`` identifies the exact playable area (for example 公司体验厅),
    while ``asset_location`` identifies the parent space whose approved setting
    image is reused by all of its zones (for example 公司办公区).
    """
    if scene is None:
        return ""
    return str(scene.asset_location or scene.location or "").strip()


def _scene_space_label(scene: ScriptScene | None) -> str:
    """Keep the authored scene name authoritative while retaining grouping as metadata."""
    if scene is None:
        return ""
    location = _scene_asset_key(scene)
    mother = str(scene.asset_location or "").strip()
    zone = str(scene.asset_zone or "").strip()
    if mother and mother != location:
        relation = f"所属空间 {mother}"
        if zone and zone not in location:
            relation += f"·{zone}"
        return f"{location}（{relation}）"
    return location


# ---------------- 读 ----------------


async def list_segments(session: AsyncSession, scene_id: str) -> list[StoryboardSegment]:
    rows = await session.scalars(
        select(StoryboardSegment)
        .where(StoryboardSegment.scene_id == scene_id)
        .order_by(StoryboardSegment.segment_no)
        .options(selectinload(StoryboardSegment.shots))
    )
    return list(rows)


async def get_segment(session: AsyncSession, segment_id: str) -> StoryboardSegment:
    seg = await session.scalar(
        select(StoryboardSegment)
        .where(StoryboardSegment.id == segment_id)
        .options(selectinload(StoryboardSegment.shots))
    )
    if seg is None:
        raise NotFound("段不存在", code="segment_not_found")
    return seg


async def list_segments_by_episode(
    session: AsyncSession, episode_id: str
) -> list[StoryboardSegment]:
    scene_ids = await session.scalars(
        select(ScriptScene.id).where(ScriptScene.episode_id == episode_id)
    )
    ids = list(scene_ids)
    if not ids:
        return []
    rows = await session.scalars(
        select(StoryboardSegment)
        .where(StoryboardSegment.scene_id.in_(ids))
        .order_by(StoryboardSegment.segment_no)
        .options(selectinload(StoryboardSegment.shots))
    )
    return list(rows)


# ---------------- 写 ----------------


_STAGE_POSITIONS: tuple[tuple[str, tuple[float, float], re.Pattern[str]], ...] = (
    ("西北侧", (28.0, 27.0), re.compile(r"西北|左上|北侧.*(?:左|西)|(?:左|西).*北侧")),
    ("东北侧", (72.0, 27.0), re.compile(r"东北|右上|北侧.*(?:右|东)|(?:右|东).*北侧")),
    ("西南侧", (28.0, 73.0), re.compile(r"西南|左下|南侧.*(?:左|西)|(?:左|西).*南侧")),
    ("东南侧", (72.0, 73.0), re.compile(r"东南|右下|南侧.*(?:右|东)|(?:右|东).*南侧")),
    ("北侧", (50.0, 24.0), re.compile(r"北侧|上方|桌后")),
    ("南侧", (50.0, 76.0), re.compile(r"南侧|下方|桌前")),
    ("西侧", (24.0, 50.0), re.compile(r"西侧|左侧|画面左")),
    ("东侧", (76.0, 50.0), re.compile(r"东侧|右侧|画面右")),
)


def _stage_xy_from_text(text: str, fallback: tuple[float, float]) -> tuple[float, float, str]:
    value = str(text or "")
    for label, (x, y), pattern in _STAGE_POSITIONS:
        if pattern.search(value):
            return x, y, label
    return fallback[0], fallback[1], _stage_position_label(*fallback)


def _stage_position_label(x: float, y: float) -> str:
    horizontal = "西" if x < 42 else "东" if x > 58 else ""
    vertical = "北" if y < 42 else "南" if y > 58 else ""
    return f"{horizontal}{vertical}侧" if horizontal or vertical else "中央表演区"


def _stage_rotation_to_center(x: float, y: float) -> float:
    return round(math.degrees(math.atan2(50.0 - y, 50.0 - x)), 1)


def _stage_contract_text(segment: StoryboardSegment) -> str:
    cached = segment.seven_seg_json or {}
    return "\n".join(
        [
            str(cached.get("axis") or ""),
            str(cached.get("blocking") or ""),
            *[
                " ".join(
                    str(value or "")
                    for value in (
                        shot.anchor_character,
                        shot.state_before,
                        shot.action,
                        shot.state_after,
                    )
                )
                for shot in segment.shots
            ],
        ]
    )


def _normalize_stage_layout(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValidationError("导演台布置必须是对象")

    def point(item: Any, *, kind: str) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise ValidationError(f"{kind}布置项必须是对象")
        x = max(4.0, min(96.0, _num(item.get("x"), 50.0)))
        y = max(4.0, min(96.0, _num(item.get("y"), 50.0)))
        normalized = {
            "anchor": str(item.get("anchor") or "")[:96],
            "label": str(item.get("label") or kind)[:96],
            "x": round(x, 2),
            "y": round(y, 2),
            "position_label": _stage_position_label(x, y),
        }
        if kind == "人物":
            normalized["facing"] = round(_num(item.get("facing"), _stage_rotation_to_center(x, y)), 1)
        return normalized

    fixed_anchors = [point(item, kind="空间锚点") for item in (value.get("fixed_anchors") or [])[:12]]
    props = [point(item, kind="道具") for item in (value.get("props") or [])[:20]]
    shots: list[dict[str, Any]] = []
    raw_shots = value.get("shots") or []
    if not isinstance(raw_shots, list):
        raise ValidationError("导演台 shots 必须是数组")
    for raw_shot in raw_shots[:20]:
        if not isinstance(raw_shot, dict):
            continue
        shot_no = int(_num(raw_shot.get("shot_no"), 0))
        if shot_no <= 0:
            continue
        characters = [point(item, kind="人物") for item in (raw_shot.get("characters") or [])[:20]]
        raw_camera = raw_shot.get("camera") if isinstance(raw_shot.get("camera"), dict) else {}
        camera = point(raw_camera, kind="摄影机")
        camera.update(
            {
                "rotation": round(_num(raw_camera.get("rotation"), _stage_rotation_to_center(camera["x"], camera["y"])), 1),
                "camera_side": str(raw_camera.get("camera_side") or "保持已建立侧")[:64],
                "shot_size": str(raw_camera.get("shot_size") or "")[:32],
                "camera_view": str(raw_camera.get("camera_view") or "")[:32],
                "camera_move": str(raw_camera.get("camera_move") or "")[:32],
                "background_anchor": str(raw_camera.get("background_anchor") or "")[:240],
            }
        )
        shots.append({"shot_no": shot_no, "characters": characters, "camera": camera})
    if not shots:
        raise ValidationError("导演台至少需要一个镜头布置")
    return {
        "version": 3,
        "source": "manual" if value.get("source") == "manual" else "auto",
        "confirmed": value.get("confirmed") is True,
        "scene_label": str(value.get("scene_label") or "场景")[:120],
        "zone_label": str(value.get("zone_label") or "中央表演区")[:120],
        "axis_label": str(value.get("axis_label") or "保持本场主轴")[:300],
        "fixed_anchors": fixed_anchors,
        "props": props,
        "shots": shots,
    }


async def auto_stage_layout(
    session: AsyncSession, owner_id: str, segment_id: str
) -> dict[str, Any]:
    """把智能体已有的调度与机位合同编译成可视化导演台，不额外消耗一次 LLM。"""
    segment = await get_segment(session, segment_id)
    await project_service.get_project(session, owner_id, segment.project_id)
    scene = await session.get(ScriptScene, segment.scene_id)
    if scene is None:
        raise NotFound("场不存在", code="scene_not_found")
    episode = await session.get(ScriptEpisode, scene.episode_id)
    anchors = await script_service.subject_anchors(session, segment.project_id)
    cast_by_name = {str(item.get("name") or ""): item for item in anchors.get("characters", [])}
    names = [str(name).strip() for name in (scene.characters_json or []) if str(name).strip()]
    cached = dict(segment.seven_seg_json or {})
    contract_rows = {
        int(item.get("shot_no") or 0): item
        for item in (cached.get("camera_contract") or [])
        if isinstance(item, dict)
    }
    contract_text = _stage_contract_text(segment)
    ring = [(28.0, 28.0), (72.0, 28.0), (72.0, 72.0), (28.0, 72.0), (50.0, 22.0), (78.0, 50.0)]
    base_characters: list[dict[str, Any]] = []
    for index, name in enumerate(names):
        fallback = ring[index % len(ring)]
        mention = re.search(rf"{re.escape(name)}[^；。\n]{{0,100}}", contract_text)
        x, y, label = _stage_xy_from_text(mention.group(0) if mention else contract_text, fallback)
        cast = cast_by_name.get(name) or {}
        base_characters.append(
            {
                "anchor": str(cast.get("anchor") or name),
                "label": name,
                "x": x,
                "y": y,
                "position_label": label,
                "facing": _stage_rotation_to_center(x, y),
            }
        )

    props: list[dict[str, Any]] = []
    prop_offsets = [(-14.0, 0.0), (14.0, 0.0), (0.0, 14.0), (0.0, -14.0)]
    for item in anchors.get("props", []):
        if episode is not None and int(item.get("scene_no") or 0) != int(scene.scene_no or 0):
            continue
        dx, dy = prop_offsets[len(props) % len(prop_offsets)]
        props.append(
            {
                "anchor": str(item.get("anchor") or item.get("name") or ""),
                "label": str(item.get("name") or "道具"),
                "x": 50.0 + dx,
                "y": 50.0 + dy,
                "position_label": "中央表演区",
            }
        )

    background_labels = list(
        dict.fromkeys(
            str(item.get("background_anchor") or "").strip()
            for item in contract_rows.values()
            if str(item.get("background_anchor") or "").strip()
        )
    )
    fixed_anchors = [
        {"anchor": "scene-entry", "label": "场景入口", "x": 8.0, "y": 50.0, "position_label": "西侧"},
    ]
    anchor_slots = [(50.0, 8.0), (92.0, 50.0), (50.0, 92.0)]
    for index, label in enumerate(background_labels[:3]):
        x, y = anchor_slots[index]
        short_label = label if len(label) <= 18 else f"背景参照 {index + 1}"
        fixed_anchors.append(
            {"anchor": f"background-{index + 1}", "label": short_label, "x": x, "y": y, "position_label": _stage_position_label(x, y)}
        )

    shots: list[dict[str, Any]] = []
    camera_slots = [(24.0, 84.0), (50.0, 88.0), (76.0, 84.0), (18.0, 66.0), (82.0, 66.0)]
    for index, shot in enumerate(sorted(segment.shots, key=lambda item: item.shot_no)):
        contract = contract_rows.get(int(shot.shot_no or 0), {})
        fallback = camera_slots[index % len(camera_slots)]
        x, y, label = _stage_xy_from_text(str(contract.get("camera_position") or ""), fallback)
        shots.append(
            {
                "shot_no": shot.shot_no,
                "characters": [dict(item) for item in base_characters],
                "camera": {
                    "anchor": f"camera-{shot.shot_no}",
                    "label": f"镜 {shot.shot_no}",
                    "x": x,
                    "y": y,
                    "position_label": label,
                    "rotation": _stage_rotation_to_center(x, y),
                    "camera_side": str(contract.get("camera_side") or "保持已建立侧"),
                    "shot_size": shot.shot_size,
                    "camera_view": shot.camera_view,
                    "camera_move": shot.camera_move,
                    "background_anchor": str(contract.get("background_anchor") or "保持固定空间地标"),
                },
            }
        )

    layout = _normalize_stage_layout(
        {
            "source": "auto",
            "confirmed": False,
            "scene_label": _scene_space_label(scene),
            "zone_label": str(scene.asset_zone or scene.location or "中央表演区"),
            "axis_label": str(cached.get("axis") or "保持本场人物与行动目标形成的主轴"),
            "fixed_anchors": fixed_anchors,
            "props": props,
            "shots": shots,
        }
    )
    latest = dict(segment.seven_seg_json or {})
    latest["stage_layout"] = layout
    latest.pop("h3_prompt_cache", None)
    segment.seven_seg_json = latest
    segment.qc_status = "stale"
    await session.commit()
    return layout


async def update_stage_layout(
    session: AsyncSession, owner_id: str, segment_id: str, value: Any
) -> dict[str, Any]:
    segment = await get_segment(session, segment_id)
    await project_service.get_project(session, owner_id, segment.project_id)
    layout = _normalize_stage_layout(
        {**value, "source": "manual", "confirmed": True}
        if isinstance(value, dict)
        else value
    )
    shot_numbers = {int(shot.shot_no or 0) for shot in segment.shots}
    layout_numbers = {int(item.get("shot_no") or 0) for item in layout["shots"]}
    if shot_numbers != layout_numbers:
        raise ValidationError(
            "导演台镜头与正式分镜不一致",
            detail={"expected": sorted(shot_numbers), "actual": sorted(layout_numbers)},
            hint="点击“恢复自动”重新按当前正式镜头布置",
        )
    latest = dict(segment.seven_seg_json or {})
    latest["stage_layout"] = layout
    latest.pop("h3_prompt_cache", None)
    segment.seven_seg_json = latest
    segment.qc_status = "stale"
    await session.commit()
    return layout


def _num(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _shot_payload_issues(payload: dict[str, Any], shot_no: int) -> None:
    """把枚举错误做成可修复提示 —— Agent 一轮就能改对。"""
    for field_name, pool, label in (
        ("shot_size", camera_rules.SHOT_SIZE, "景别"),
        ("camera_view", camera_rules.CAMERA_VIEW, "视角"),
        ("camera_move", camera_rules.CAMERA_MOVE, "运镜"),
    ):
        value = str(payload.get(field_name) or "").strip()
        if value and value not in pool:
            raise ValidationError(
                f"镜头{shot_no} 的{label}「{value}」不在枚举内",
                detail={
                    "shot_no": shot_no,
                    "field": field_name,
                    "valid_values": pool,
                },
                hint=f"{label}只能是：{' / '.join(pool)}",
            )


def _apply_shot(shot: StoryboardShot, payload: dict[str, Any]) -> None:
    _shot_payload_issues(payload, shot.shot_no)
    shot.beat_start = int(_num(payload.get("beat_start"), 1))
    shot.beat_end = int(_num(payload.get("beat_end"), shot.beat_start))
    shot.duration_s = _num(payload.get("duration_s"), 2)
    shot.shot_size = str(payload.get("shot_size") or shot.shot_size).strip()
    shot.camera_view = str(payload.get("camera_view") or shot.camera_view).strip()
    shot.camera_move = str(payload.get("camera_move") or shot.camera_move).strip()
    shot.anchor_character = str(payload.get("anchor_character") or "")[:64]
    shot.narrative_function = str(payload.get("narrative_function") or "")
    shot.expression = str(payload.get("expression") or "")
    shot.emphasis = str(payload.get("emphasis") or "")[:64]
    shot.state_before = str(payload.get("state_before") or "")
    shot.state_after = str(payload.get("state_after") or "")
    shot.action = str(payload.get("action") or "")
    shot.sound = str(payload.get("sound") or "")
    shot.dialogue = str(payload.get("dialogue") or "")
    shot.tone = str(payload.get("tone") or "")[:32]
    shot.light = str(payload.get("light") or "")


async def upsert_segment(
    session: AsyncSession,
    owner_id: str,
    project_id: str,
    payload: dict[str, Any],
) -> StoryboardSegment:
    """整段批量写入：段头 + 全部镜头一次落库。"""
    scene_id = str(payload.get("scene_id") or "")
    if not scene_id:
        raise ValidationError("缺少 scene_id")

    scene = await session.get(ScriptScene, scene_id)
    if scene is None:
        raise NotFound("场不存在", code="scene_not_found")

    # 校验场确实属于该项目，防止跨项目写入
    from app.domain.models.script import ScriptEpisode

    episode = await session.get(ScriptEpisode, scene.episode_id)
    if episode is None or episode.project_id != project_id:
        raise NotFound("场不属于该项目", code="scene_not_in_project")

    segment_no = int(_num(payload.get("segment_no"), 0))
    if segment_no <= 0:
        raise ValidationError("segment_no 必须从 1 开始")

    project = await project_service.get_project(session, owner_id, project_id)
    if project.status != "locked":
        raise ValidationError(
            "项目七道前置锁未锁完，不能切分镜",
            code="project_not_locked",
            hint="先提交七锁",
        )

    seg = await session.scalar(
        select(StoryboardSegment).where(
            StoryboardSegment.scene_id == scene_id,
            StoryboardSegment.segment_no == segment_no,
        )
    )
    if seg is None:
        seg = StoryboardSegment(
            scene_id=scene_id, project_id=project_id, segment_no=segment_no
        )
        session.add(seg)

    locks = project.locks_json or {}
    seg.beat_start = int(_num(payload.get("beat_start"), 1))
    seg.beat_end = int(_num(payload.get("beat_end"), seg.beat_start))
    target_duration_s = int(_num(payload.get("target_duration_s"), 0))
    model_version = str(payload.get("model") or locks.get("model_version") or "")
    if model_version in {"minimax-h3", "MiniMax-H3", "minimax-h3-lite"} and target_duration_s not in H3_DURATIONS:
        raise ValidationError(
            f"H3 生成段不支持 {target_duration_s}s",
            code="h3_duration_invalid",
            detail={"field": "target_duration_s", "valid": list(H3_DURATIONS)},
            hint="只能使用 4–15 秒整数，不允许前端静默取整",
        )
    seg.target_duration_s = target_duration_s
    seg.splice_mode = str(payload.get("splice_mode") or locks.get("splice_mode") or "")[:32]
    seg.model = str(payload.get("model") or locks.get("model_version") or "")[:32]
    seg.resolution = str(payload.get("resolution") or "")[:16]
    seg.ratio = str(payload.get("ratio") or locks.get("aspect_ratio") or "")[:16]
    if payload.get("node_ref"):
        seg.node_ref = str(payload["node_ref"])[:64]

    # 七段式的补充信息：站位声明 / 音效 / 手填角色锚点 / 场景道具锚点
    if payload.get("seven_seg") is not None:
        if not isinstance(payload["seven_seg"], dict):
            raise ValidationError("seven_seg 必须是对象")
        seg.seven_seg_json = {**(seg.seven_seg_json or {}), **payload["seven_seg"]}

    await session.flush()

    shots_payload = payload.get("shots")
    if shots_payload is not None:
        if not isinstance(shots_payload, list):
            raise ValidationError("shots 必须是数组")
        kept: set[int] = set()
        for sp in shots_payload:
            shot_no = int(_num(sp.get("shot_no"), 0))
            if shot_no <= 0:
                raise ValidationError("镜头的 shot_no 必须从 1 开始")
            shot = await session.scalar(
                select(StoryboardShot).where(
                    StoryboardShot.segment_id == seg.id,
                    StoryboardShot.shot_no == shot_no,
                )
            )
            if shot is None:
                shot = StoryboardShot(segment_id=seg.id, shot_no=shot_no)
                session.add(shot)
                await session.flush()
            _apply_shot(shot, sp)
            kept.add(shot_no)

        stale = await session.scalars(
            select(StoryboardShot).where(StoryboardShot.segment_id == seg.id)
        )
        for s in stale:
            if s.shot_no not in kept:
                await session.delete(s)

        shot_total = round(sum(_num(item.get("duration_s"), 0) for item in shots_payload), 2)
        if abs(shot_total - target_duration_s) > 0.01:
            raise ValidationError(
                f"镜头总时长 {shot_total:g}s 与生成段 {target_duration_s}s 不一致",
                code="shot_duration_mismatch",
                detail={"shot_total": shot_total, "segment_target": target_duration_s},
            )

    await session.commit()
    return await get_segment(session, seg.id)


async def delete_segment(session: AsyncSession, segment_id: str) -> None:
    seg = await get_segment(session, segment_id)
    await session.delete(seg)
    await session.commit()


async def set_shot_camera(
    session: AsyncSession,
    shot_id: str,
    *,
    shot_size: str | None = None,
    camera_view: str | None = None,
    camera_move: str | None = None,
) -> dict[str, Any]:
    """单镜机位修正。非法值直接返回合法枚举，Agent 一轮改对。"""
    shot = await session.get(StoryboardShot, shot_id)
    if shot is None:
        raise NotFound("镜头不存在", code="shot_not_found")

    payload = {
        "shot_size": shot_size if shot_size is not None else shot.shot_size,
        "camera_view": camera_view if camera_view is not None else shot.camera_view,
        "camera_move": camera_move if camera_move is not None else shot.camera_move,
    }
    _shot_payload_issues(payload, shot.shot_no)

    shot.shot_size = payload["shot_size"]
    shot.camera_view = payload["camera_view"]
    shot.camera_move = payload["camera_move"]
    await session.commit()

    # 改完立刻回一份段级质检，让 Agent 马上看到有没有新问题
    seg = await get_segment(session, shot.segment_id)
    issues = camera_rules.validate_shots(seg.shots, float(seg.target_duration_s))
    return {
        "shot": {
            "id": shot.id,
            "shot_no": shot.shot_no,
            "shot_size": shot.shot_size,
            "camera_view": shot.camera_view,
            "camera_move": shot.camera_move,
        },
        "segment_qc_status": camera_rules.worst_severity(issues),
        "segment_issues": [i.to_dict() for i in issues],
    }


def _repair_storyboard_value(
    segment: StoryboardSegment,
    scene: ScriptScene,
) -> dict[str, Any]:
    """Rebuild the previs contract from the authoritative persisted shots.

    This is an engineering repair, not a second creative pass: it keeps every shot, duration,
    camera choice and generated video intact while replacing panels that refer to missing shots or
    contradict the formal shot list.
    """
    from app.domain.services.storyboard_writer_service import _compile_clean_grid_prompt

    shots = list(sorted(segment.shots, key=lambda item: item.shot_no))
    if not shots:
        raise ValidationError("当前生成段没有正式镜头，无法修复故事板", code="storyboard_repair_no_shots")

    seven = dict(segment.seven_seg_json or {})
    previous = dict(seven.get("storyboard") or {})
    camera_rows = {
        int(item.get("shot_no") or 0): item
        for item in (seven.get("camera_contract") or [])
        if isinstance(item, dict)
    }

    shot_numbers = [int(item.shot_no) for item in shots]
    if len(shot_numbers) == 1:
        assignments = shot_numbers * 4
    elif len(shot_numbers) == 2:
        assignments = [shot_numbers[0], shot_numbers[0], shot_numbers[1], shot_numbers[1]]
    elif len(shot_numbers) == 3:
        assignments = [shot_numbers[0], shot_numbers[0], shot_numbers[1], shot_numbers[2]]
    else:
        assignments = shot_numbers

    scene_ref = f"图SCN-{str(scene.asset_location or scene.location or '').strip()}"
    panels: list[dict[str, Any]] = []
    by_no = {int(item.shot_no): item for item in shots}
    for index, shot_no in enumerate(assignments):
        shot = by_no[shot_no]
        phase = "起始" if index == 0 else "出口" if index == len(assignments) - 1 else "反应" if index == len(assignments) - 2 else "过程"
        if phase == "起始":
            description_parts = [shot.state_before, shot.action]
        elif phase == "出口":
            description_parts = [shot.action, shot.state_after]
        elif phase == "反应":
            description_parts = [shot.expression, shot.state_after, shot.action]
        else:
            description_parts = [shot.action, shot.expression]
        description = "；".join(dict.fromkeys(item.strip() for item in description_parts if str(item or "").strip()))

        camera = camera_rows.get(shot_no, {})
        blocking = "；".join(
            item
            for item in (
                f"主体：{shot.anchor_character}" if shot.anchor_character else "",
                str(camera.get("camera_position") or ""),
                str(camera.get("screen_direction") or ""),
                f"背景锚点：{camera.get('background_anchor')}" if camera.get("background_anchor") else "",
            )
            if item
        ) or f"按{shot.shot_size}、{shot.camera_view}保持主体与场景关系"
        refs = [
            item
            for item in (
                f"图CHR-{shot.anchor_character}" if shot.anchor_character else "",
                scene_ref,
            )
            if item
        ]
        panels.append(
            {
                "panel_id": f"段{segment.segment_no}-P{index + 1}",
                "phase": phase,
                "shot_no": shot_no,
                "camera": " / ".join((shot.shot_size, shot.camera_view, shot.camera_move)),
                "description": description or f"镜头{shot_no}的{phase}动作相位",
                "blocking_and_gaze": blocking,
                "asset_refs": refs,
            }
        )

    axis = str(seven.get("axis") or "").strip()
    first, last = shots[0], shots[-1]
    old_entrance = dict(previous.get("entrance_frame") or {})
    old_exit = dict(previous.get("exit_frame") or {})
    entrance = {
        "characters": str(first.state_before or old_entrance.get("characters") or first.anchor_character or "首镜主体进入动作起势"),
        "hands": str(old_entrance.get("hands") or first.state_before or "手位承接首镜起始状态"),
        "props": str(old_entrance.get("props") or first.state_before or "道具状态承接首镜起始状态"),
        "light": str(first.light or old_entrance.get("light") or "沿用本场既定光线"),
        "axis": str(axis or old_entrance.get("axis") or "沿用本场关系轴"),
        "unfinished_action": str(first.action or old_entrance.get("unfinished_action") or "首镜动作即将开始"),
    }
    exit_frame = {
        "characters": str(last.state_after or old_exit.get("characters") or last.anchor_character or "末镜主体保持动作终态"),
        "hands": str(old_exit.get("hands") or last.state_after or "手位保持末镜终态"),
        "props": str(old_exit.get("props") or last.state_after or "道具保持末镜终态"),
        "light": str(last.light or old_exit.get("light") or "沿用本场既定光线"),
        "axis": str(axis or old_exit.get("axis") or "沿用本场关系轴"),
        "unfinished_action": str(last.action or old_exit.get("unfinished_action") or "末镜动作完成"),
    }
    columns = max(2, (len(panels) + 1) // 2)
    layout = f"2×{columns}"
    prompt = _compile_clean_grid_prompt(layout=layout, panels=panels)
    return {
        **previous,
        "layout": layout,
        "panel_count": len(panels),
        "panels": panels,
        "entrance_frame": entrance,
        "exit_frame": exit_frame,
        "clean_grid_prompt": prompt,
    }


async def repair_segment_storyboard_contract(
    session: AsyncSession,
    owner_id: str,
    segment_id: str,
) -> StoryboardSegment:
    """Repair storyboard/shot conflicts without replacing shots or generated videos."""
    segment = await get_segment(session, segment_id)
    await project_service.get_project(session, owner_id, segment.project_id)
    scene = await session.get(ScriptScene, segment.scene_id)
    if scene is None:
        raise NotFound("场不存在", code="scene_not_found")

    storyboard = _repair_storyboard_value(segment, scene)
    seven = dict(segment.seven_seg_json or {})
    seven["storyboard"] = storyboard
    seven["clean_grid_prompt"] = storyboard["clean_grid_prompt"]
    seven["entrance_frame"] = storyboard["entrance_frame"]
    seven["exit_frame"] = storyboard["exit_frame"]
    seven["p3_checklist"] = (
        f"故事板图：段{segment.segment_no} ✅ {storyboard['panel_count']}格({storyboard['layout']})"
    )
    seven["p45_previs_prompt"] = (
        f"P4.5 PREVIS｜段{segment.segment_no}｜{storyboard['layout']}｜"
        + " → ".join(
            f"{item['panel_id']}[{item['phase']}] {item['camera']}：{item['description']}"
            for item in storyboard["panels"]
        )
        + "。仅供预演沟通，不作为视频参考素材。"
    )
    seven.pop("h3_prompt_cache", None)
    segment.seven_seg_json = seven
    segment.qc_status = "stale"
    await session.commit()

    from app.domain.services import activity_log

    activity_log.record(
        "storyboard",
        f"修复故事板合同 · 段{segment.segment_no}",
        f"保留 {len(segment.shots)} 个正式镜头、原时长与已有视频，只按镜头重建 {storyboard['panel_count']} 个动作相位",
        status="ok",
        meta={"segment_id": segment.id, "scene_id": segment.scene_id, "phase": "storyboard_contract_repaired"},
        project_id=segment.project_id,
    )
    return await get_segment(session, segment.id)


# ---------------- 节拍覆盖率 ----------------


async def beat_coverage(session: AsyncSession, episode_id: str) -> dict[str, Any]:
    """对账：每个节拍是否被恰好一个镜头认领。"""
    scenes = list(
        await session.scalars(
            select(ScriptScene)
            .where(ScriptScene.episode_id == episode_id)
            .options(selectinload(ScriptScene.beats))
            .order_by(ScriptScene.scene_no)
        )
    )

    result: list[dict[str, Any]] = []
    all_ready = True

    for sc in scenes:
        segments = await list_segments(session, sc.id)
        beat_nos = [b.beat_no for b in sc.beats]
        claims: dict[int, list[str]] = {n: [] for n in beat_nos}

        for seg in segments:
            for shot in seg.shots:
                for n in range(shot.beat_start, shot.beat_end + 1):
                    claims.setdefault(n, []).append(f"S{seg.segment_no}-镜{shot.shot_no}")

        missing = [n for n in beat_nos if not claims.get(n)]
        conflicts = [
            {"beat_no": n, "claimed_by": v}
            for n, v in claims.items()
            if len(v) > 1
        ]
        # 段跨度必须落在该场节拍范围内
        out_of_range = [
            f"S{seg.segment_no}({seg.beat_start}-{seg.beat_end})"
            for seg in segments
            if beat_nos and (seg.beat_start < beat_nos[0] or seg.beat_end > beat_nos[-1])
        ]

        ready = not missing and not conflicts and not out_of_range and len(segments) > 0
        all_ready = all_ready and ready

        result.append(
            {
                "scene_id": sc.id,
                "scene_no": sc.scene_no,
                "location": sc.location,
                "beat_total": len(beat_nos),
                "segment_count": len(segments),
                "missing": missing,
                "conflicts": conflicts,
                "out_of_range": out_of_range,
                "ready": ready,
            }
        )

    return {"episode_id": episode_id, "scenes": result, "ready": all_ready}


# ---------------- 场次成片：技能拆镜 + 方案组装 ----------------


async def design_storyboard_scene_with_skill(
    session: AsyncSession,
    owner_id: str,
    scene_id: str,
    *,
    force: bool = False,
    model: str | None = None,
) -> dict[str, Any]:
    """专业拆镜工具：按老李技能设计并落库，供 Agent 调用。"""
    scene = await session.get(ScriptScene, scene_id)
    if scene is None:
        raise NotFound("场不存在", code="scene_not_found")
    episode = await session.get(ScriptEpisode, scene.episode_id)
    if episode is None:
        raise NotFound("集不存在", code="episode_not_found")
    episode_scenes = list(
        await session.scalars(
            select(ScriptScene)
            .where(ScriptScene.episode_id == episode.id)
            .options(selectinload(ScriptScene.beats))
        )
    )
    episode_beats = [beat for item in episode_scenes for beat in item.beats]
    quality = script_writer_service.quality_report_from_metrics(
        est_seconds=sum(int(beat.est_seconds or 0) for beat in episode_beats),
        target_duration_s=int(episode.target_duration_s or 0),
        scene_count=len(episode_scenes),
        beat_count=len(episode_beats),
        dialogue_chars=sum(
            len(beat.dialogue or "") for beat in episode_beats if beat.kind == "dialogue"
        ),
    )
    if episode.status == "needs_revision" or not quality["ok"]:
        raise ValidationError(
            "本集正文尚未通过时长与结构验收，不能生成正式分镜",
            code="script_needs_revision",
            hint="先在剧本工作区执行“检查并完善”，通过后再生成分镜",
        )
    project = await project_service.get_project(session, owner_id, episode.project_id)
    if project.status != "locked":
        raise ValidationError(
            "项目七道前置锁未锁完，不能切分镜",
            code="project_not_locked",
            hint="先提交七锁",
        )

    existing = await list_segments(session, scene_id)
    if existing and not force:
        seg = existing[0]
        return {
            "created": False,
            "scene_id": scene_id,
            "segment_id": seg.id,
            "shots": len(seg.shots),
            "duration_s": seg.target_duration_s,
            "reason": "该场已有分镜段，未覆盖",
        }

    beats = list(
        await session.scalars(
            select(ScriptBeat)
            .where(ScriptBeat.scene_id == scene_id)
            .order_by(ScriptBeat.beat_no)
        )
    )
    if not beats:
        raise ValidationError(
            "这一场还没有节拍，先有剧本才有镜头",
            code="scene_no_beats",
            hint="去导演台把这场戏写出来，或让智能体补上",
        )

    from app.domain.services import activity_log, storyboard_writer_service

    activity_log.record(
        "storyboard",
        f"专业拆镜工具 · 第{episode.episode_no}集第{scene.scene_no}场",
        f"接收 {len(beats)} 个剧本节拍，执行 sd-storyboard-engine V7.4.26 合同",
        status="pending",
        meta={
            "episode_no": episode.episode_no,
            "scene_no": scene.scene_no,
            "scene_id": scene.id,
            "beat_count": len(beats),
            "skill": "sd-storyboard-engine",
            "phase": "design",
        },
    )
    activity_token = activity_log.project_id_var.set(project.id)
    try:
        payloads = await storyboard_writer_service.design_scene(
            session,
            model=model,
            project=project,
            episode=episode,
            scene=scene,
            beats=beats,
        )
    finally:
        activity_log.project_id_var.reset(activity_token)
    # 新稿先通过完整技能合同，之后再替换旧稿；模型或门禁失败不会破坏原产物。
    if existing:
        for old in existing:
            await session.delete(old)
        await session.flush()
    seg_ids: list[str] = []
    for payload in payloads:
        seg = await upsert_segment(session, owner_id, project.id, payload)
        seg_ids.append(seg.id)

    shot_count = sum(len(payload["shots"]) for payload in payloads)
    total = sum(int(payload["target_duration_s"]) for payload in payloads)
    route = str((payloads[0].get("seven_seg_json") or {}).get("storyboard_route") or "drama")
    route_label = {"drama": "文戏", "combat": "动作", "fantasy_combat": "玄幻打戏"}.get(route, route)
    activity_log.record(
        "storyboard",
        f"专业拆镜工具完成 · 第{episode.episode_no}集第{scene.scene_no}场",
        f"{route_label}路由 · {len(payloads)} 个 H3 生成段 · {shot_count} 个真实镜头 · {total} 秒 · 每段含 CLEAN_GRID 提示词",
        status="ok",
        meta={
            "episode_no": episode.episode_no,
            "scene_no": scene.scene_no,
            "scene_id": scene.id,
            "segments": len(payloads),
            "shots": shot_count,
            "duration_s": total,
            "skill": "sd-storyboard-engine",
            "skill_version": "7.4.26",
            "material_mode": "M1",
            "storyboard_route": route,
            "phase": "persisted",
        },
    )

    return {
        "created": True,
        "scene_id": scene_id,
        "segment_id": seg_ids[0],
        "segment_ids": seg_ids,
        "segments": len(seg_ids),
        "shots": shot_count,
        "duration_s": total,
        "over_limit": False,
        "limit_s": storyboard_writer_service.MAX_SEGMENT_SECONDS,
        "engine": storyboard_writer_service.SKILL_NAME,
        "skill_version": storyboard_writer_service.SKILL_VERSION,
    }


async def auto_storyboard_scene(
    session: AsyncSession,
    owner_id: str,
    scene_id: str,
    *,
    force: bool = False,
    model: str | None = None,
) -> dict[str, Any]:
    """由专用拆镜智能体直接执行技能并复核产物。

    通用 Agent 的多轮工具规划会在每轮重发技能地图、整集正文和工具历史，曾让
    一场拆镜消耗 10~90 万 token。专业执行器本身已经读取 sd-storyboard-engine、
    调用模型并执行两版门禁，因此这里不再套一层开放式 Agent 循环。
    """
    scene = await session.get(ScriptScene, scene_id)
    if scene is None:
        raise NotFound("场不存在", code="scene_not_found")
    episode = await session.get(ScriptEpisode, scene.episode_id)
    if episode is None:
        raise NotFound("集不存在", code="episode_not_found")
    project = await project_service.get_project(session, owner_id, episode.project_id)

    existing = await list_segments(session, scene_id)
    if existing and not force:
        first = existing[0]
        return {
            "created": False,
            "scene_id": scene_id,
            "segment_id": first.id,
            "segment_ids": [item.id for item in existing],
            "segments": len(existing),
            "shots": sum(len(item.shots) for item in existing),
            "duration_s": sum(float(item.target_duration_s or 0) for item in existing),
            "reason": "该场已有分镜段，未覆盖",
        }

    from app.domain.models.skill import Skill
    from app.domain.models.user import AppUser
    from app.domain.services import activity_log, agent_service, skill_service

    # 场次按钮就是系统技能入口。若子技能已安装但项目还未单独绑定，自动补上绑定；
    # 专用执行器随后从已安装技能目录读取当前版本的关键章节。
    skill = await session.scalar(
        select(Skill).where(Skill.name == "sd-storyboard-engine", Skill.enabled.is_(True))
    )
    if skill is None:
        raise ValidationError(
            "系统未安装 sd-storyboard-engine，不能启动智能体拆镜",
            code="storyboard_skill_missing",
            hint="到技能管理安装或重新导入漫剧老李套装",
        )
    await skill_service.bind(
        session,
        project.id,
        skill.id,
        bound_by=owner_id,
        priority=20,
    )

    user = await session.get(AppUser, owner_id)
    if user is None:
        raise NotFound("用户不存在", code="user_not_found")
    convo = await agent_service.create_session(
        session,
        user,
        project.id,
        title=f"智能体拆镜 · 第{episode.episode_no}集第{scene.scene_no}场",
        model=model,
    )
    await agent_service._append(
        session,
        convo.id,
        role="user",
        content=(
            f"按 sd-storyboard-engine V7.4.26 为第{episode.episode_no}集"
            f"第{scene.scene_no}场生成正式分镜、H3 生成段和 CLEAN_GRID 故事板。"
        ),
    )
    convo.message_count = 1
    await session.commit()
    activity_log.record(
        "storyboard",
        f"启动拆镜智能体 · 第{episode.episode_no}集第{scene.scene_no}场",
        "专用智能体直达专业拆镜执行器；单次生成，合同失败时最多修正一次",
        status="pending",
        meta={
            "agent_session_id": convo.id,
            "episode_id": episode.id,
            "episode_no": episode.episode_no,
            "scene_id": scene.id,
            "scene_no": scene.scene_no,
            "model": convo.model,
            "mode": "dedicated_storyboard_agent",
            "max_attempts": 2,
            "workflow": ["读取分镜技能关键章节", "生成正式分镜", "合同修正（按需）", "节拍覆盖与机位质检"],
        },
        project_id=project.id,
    )

    try:
        tool_result = await design_storyboard_scene_with_skill(
            session,
            owner_id,
            scene_id,
            force=force,
            model=model,
        )
    except Exception as exc:
        message = getattr(exc, "message", None) or str(exc)
        await agent_service._append(
            session,
            convo.id,
            role="assistant",
            content=f"拆镜未通过门禁：{message}",
        )
        convo.message_count = 2
        await session.commit()
        activity_log.record(
            "storyboard",
            f"专用拆镜智能体失败 · 第{episode.episode_no}集第{scene.scene_no}场",
            str(message)[:240],
            status="fail",
            meta={
                "agent_session_id": convo.id,
                "model": convo.model,
                "mode": "dedicated_storyboard_agent",
            },
            project_id=project.id,
        )
        raise

    rows = await list_segments(session, scene_id)
    if not rows or tool_result is None:
        raise ValidationError(
            "拆镜智能体没有调用专业拆镜工具，未写入任何分镜",
            code="storyboard_agent_no_output",
            hint="查看智能体会话中的工具调用记录后重试本场",
        )

    bad_storyboards: list[int] = []
    for item in rows:
        storyboard = (item.seven_seg_json or {}).get("storyboard")
        if not isinstance(storyboard, dict) or not storyboard.get("clean_grid_prompt"):
            bad_storyboards.append(item.segment_no)
    invalid_durations = [
        item.segment_no
        for item in rows
        if int(item.target_duration_s or 0) not in H3_DURATIONS
    ]
    qc_failures: list[dict[str, Any]] = []
    for item in rows:
        report = await qc_segment(session, item.id)
        if report.get("qc_status") == "fail":
            qc_failures.append(
                {
                    "segment_no": item.segment_no,
                    "issues": report.get("issues") or [],
                }
            )
    coverage = await beat_coverage(session, episode.id)
    current_coverage = next(
        (
            item
            for item in coverage.get("scenes", [])
            if item.get("scene_id") == scene_id
        ),
        None,
    )
    coverage_ready = bool(current_coverage and current_coverage.get("ready"))
    if bad_storyboards or invalid_durations or qc_failures or not coverage_ready:
        raise ValidationError(
            "拆镜智能体产物未通过最终门禁",
            code="storyboard_agent_output_invalid",
            detail={
                "missing_storyboard_segments": bad_storyboards,
                "invalid_duration_segments": invalid_durations,
                "qc_failures": qc_failures,
                "coverage": current_coverage,
            },
            hint="运行日志保留了智能体会话和专业工具结果，可据此重试",
        )

    shots = sum(len(item.shots) for item in rows)
    duration = sum(int(item.target_duration_s or 0) for item in rows)
    await agent_service._append(
        session,
        convo.id,
        role="assistant",
        content=(
            f"拆镜完成：{len(rows)} 个 H3 生成段，{shots} 个镜头，"
            f"总时长 {duration} 秒；节拍覆盖与逐段质检已通过。"
        ),
        loaded_files=[
            "sd-storyboard-engine:四、工作流程",
            "sd-storyboard-engine:六、高频铁律速查",
            "sd-storyboard-engine:七、故事板图",
        ],
    )
    convo.message_count = 2
    await session.commit()
    activity_log.record(
        "storyboard",
        f"拆镜智能体完成 · 第{episode.episode_no}集第{scene.scene_no}场",
        f"{len(rows)} 个 H3 生成段 · {shots} 个镜头 · {duration} 秒 · 已保存故事板提示词",
        status="ok",
        meta={
            "agent_session_id": convo.id,
            "loaded_files": [
                "sd-storyboard-engine:四、工作流程",
                "sd-storyboard-engine:六、高频铁律速查",
                "sd-storyboard-engine:七、故事板图",
            ],
            "tool_calls": 1,
            "model": convo.model,
            "mode": "dedicated_storyboard_agent",
            "segments": len(rows),
            "shots": shots,
            "duration_s": duration,
            "coverage_ready": coverage_ready,
        },
        project_id=project.id,
    )
    return {
        "created": True,
        "scene_id": scene_id,
        "agent_session_id": convo.id,
        "segment_id": rows[0].id,
        "segment_ids": [item.id for item in rows],
        "segments": len(rows),
        "shots": shots,
        "duration_s": duration,
        "coverage_ready": coverage_ready,
        "engine": "dedicated-agent+sd-storyboard-engine",
        "skill_version": "7.4.26",
        "loaded_files": [
            "sd-storyboard-engine:四、工作流程",
            "sd-storyboard-engine:六、高频铁律速查",
            "sd-storyboard-engine:七、故事板图",
        ],
    }


async def scene_video_plan(
    session: AsyncSession, owner_id: str, scene_id: str
) -> dict[str, Any]:
    """场次成片方案：把这一场的人物 / 场景 / 道具 / 机位串成一份七段式投喂稿。

    返回：段与镜头、编译后的七段式文本、机位质检、以及三类设定各自的锚点与设定图。
    """
    scene = await session.get(ScriptScene, scene_id)
    if scene is None:
        raise NotFound("场不存在", code="scene_not_found")
    episode = await session.get(ScriptEpisode, scene.episode_id)
    if episode is None:
        raise NotFound("集不存在", code="episode_not_found")
    project = await project_service.get_project(session, owner_id, episode.project_id)
    anchors = await script_service.subject_anchors(session, project.id)
    scene_key = _scene_asset_key(scene)
    scene_anchor_key = _scene_anchor_key(scene)
    parent_scene_anchor = anchors["by_scene"].get(scene_anchor_key, "")
    view_scene_anchor = anchors.get("by_scene_view", {}).get(scene_key, "")
    scene_anchor = view_scene_anchor or parent_scene_anchor

    # 没拆镜就只报「需要拆镜」，不擅自建段 —— 建段是写操作，交给明确的「自动拆镜」动作
    segs = await list_segments(session, scene_id)
    if not segs:
        return {
            "scene_id": scene_id,
            "scene_no": scene.scene_no,
            "episode_id": episode.id,
            "segment": None,
            "segments": [],
            "shots": [],
            "plan": None,
            "need_storyboard": True,
            "subjects": {
                "characters": [],
                "scene": {
                    "location": str(scene.location or ""),
                    "asset_location": scene_anchor_key,
                    "asset_zone": str(scene.asset_zone or ""),
                    "asset_description": str(scene.asset_description or ""),
                    "int_ext": str(scene.int_ext or ""),
                    "time_of_day": str(scene.time_of_day or ""),
                    "anchor": scene_anchor,
                    "parent_anchor": parent_scene_anchor,
                    "view_anchor": view_scene_anchor or scene_anchor,
                },
                "props": [],
            },
            "assets": {},
            "limits": {"max_segment_seconds": MAX_SEGMENT_SECONDS},
        }
    seg = segs[0]

    # 故事板图按“生成段”挂载：一段一张 CLEAN_GRID，多面板只表示动作相位。
    # 它是 H3 Ref2VA 参考图，不是首帧；首帧要用单独的起始画面。
    storyboard_asset_map: dict[str, dict[str, Any]] = {}
    seg_ids = [item.id for item in segs]
    storyboard_assets = await session.scalars(
        select(Asset)
        .where(
            Asset.project_id == project.id,
            Asset.target_kind == "storyboard",
            Asset.target_id.in_(seg_ids),
            Asset.status == "ready",
        )
        .order_by(Asset.created_at.desc())
    )
    for asset in storyboard_assets:
        if not asset.target_id or asset.target_id in storyboard_asset_map:
            continue
        raw_url, thumb_url = asset_service.signed_urls(asset)
        storyboard_asset_map[asset.target_id] = {
            "asset_id": asset.id,
            "url": raw_url,
            "thumb_url": thumb_url,
            "source_prompt": str((asset.meta_json or {}).get("prompt") or ""),
        }

    # 本场用到的三类设定 + 各自的设定图资产
    cast_by_name = {c["name"]: c for c in anchors["characters"]}

    characters_out = []
    for name in list(scene.characters_json or []):
        nm = str(name).strip()
        if not nm:
            continue
        c = cast_by_name.get(nm) or {}
        characters_out.append(
            {
                "name": nm,
                "anchor": c.get("anchor", ""),
                "desc": c.get("desc", ""),
                "role": c.get("role", ""),
            }
        )

    props_out = []
    for p in anchors["props"]:
        if int(p.get("scene_no") or 0) != int(scene.scene_no or 0):
            continue
        props_out.append(
            {"name": p["name"], "anchor": p["anchor"], "desc": p.get("desc", "")}
        )

    scene_out = {
        "location": str(scene.location or ""),
        "asset_location": scene_anchor_key,
        "asset_zone": str(scene.asset_zone or ""),
        "asset_description": str(scene.asset_description or ""),
        "int_ext": str(scene.int_ext or ""),
        "time_of_day": str(scene.time_of_day or ""),
        "anchor": scene_anchor,
        "parent_anchor": parent_scene_anchor,
        "view_anchor": view_scene_anchor or scene_anchor,
    }

    # 设定图：按锚点码找同项目下的资产
    wanted = [c["anchor"] for c in characters_out if c["anchor"]]
    wanted += [p["anchor"] for p in props_out if p["anchor"]]
    for anchor in (parent_scene_anchor, view_scene_anchor):
        if anchor and anchor not in wanted:
            wanted.append(anchor)
    target_anchor_map = script_service.subject_target_anchor_map(anchors)
    wanted_target_anchors = {
        target_id: anchor
        for target_id, anchor in target_anchor_map.items()
        if anchor in wanted
    }
    asset_map: dict[str, dict[str, Any]] = {}
    pending_asset_map: dict[str, dict[str, Any]] = {}
    if wanted:
        rows = await session.scalars(
            select(Asset)
            .where(
                Asset.project_id == project.id,
                or_(
                    Asset.anchor_code.in_(wanted),
                    Asset.target_id.in_(list(wanted_target_anchors)),
                ),
                Asset.status == "ready",
            )
            .order_by(Asset.created_at.desc())
        )
        for a in rows:
            canonical_anchor = wanted_target_anchors.get(str(a.target_id or ""))
            resolved_anchor = canonical_anchor or str(a.anchor_code or "")
            if resolved_anchor not in wanted:
                continue
            if (
                asset_service.subject_review_status(a)
                == asset_service.SUBJECT_REVIEW_PENDING
            ):
                if resolved_anchor not in pending_asset_map:
                    pending_asset_map[resolved_anchor] = {
                        "asset_id": a.id,
                        "url": None,
                        "thumb_url": None,
                    }
                continue
            if not asset_service.is_confirmed_subject_asset(a):
                continue
            if resolved_anchor not in asset_map:
                asset_map[resolved_anchor] = {
                    "asset_id": a.id,
                    "url": None,
                    "thumb_url": None,
                }

    for code in list(asset_map):
        a = await asset_service.get_asset(session, asset_map[code]["asset_id"])
        urls = asset_service.signed_urls(a)
        asset_map[code] = {
            "asset_id": a.id,
            "url": urls[0],
            "thumb_url": urls[1],
        }

    for code in list(pending_asset_map):
        a = await asset_service.get_asset(
            session, pending_asset_map[code]["asset_id"]
        )
        urls = asset_service.signed_urls(a)
        pending_asset_map[code] = {
            "asset_id": a.id,
            "url": urls[0],
            "thumb_url": urls[1],
        }

    def _shot_out(x: Any) -> dict[str, Any]:
        return {
            "shot_no": x.shot_no,
            "beat_start": x.beat_start,
            "beat_end": x.beat_end,
            "duration_s": x.duration_s,
            "shot_size": x.shot_size,
            "camera_view": x.camera_view,
            "camera_move": x.camera_move,
            "anchor_character": x.anchor_character,
            "narrative_function": x.narrative_function,
            "expression": x.expression,
            "emphasis": x.emphasis,
            "state_before": x.state_before,
            "state_after": x.state_after,
            "action": x.action,
            "dialogue": x.dialogue,
            "tone": x.tone,
            "keyframe_asset_id": x.keyframe_asset_id,
        }

    # 一场可能拆成多段（单段上限 15 秒），每段各自一份七段式、各自一条视频
    segment_plans: list[dict[str, Any]] = []
    for sg in segs:
        compiled = await compile_segment(session, owner_id, sg.id)
        cached = sg.seven_seg_json or {}
        storyboard = cached.get("storyboard") if isinstance(cached.get("storyboard"), dict) else None
        if storyboard:
            from app.domain.services import storyboard_writer_service

            storyboard = storyboard_writer_service.bind_storyboard_scene_asset(
                storyboard,
                f"图SCN-{scene_key}" if scene_key else "",
            )
        storyboard_asset = storyboard_asset_map.get(sg.id)
        if storyboard_asset and storyboard:
            current_prompt = str(storyboard.get("clean_grid_prompt") or "")
            source_prompt = str(storyboard_asset.pop("source_prompt", ""))
            storyboard_asset["stale"] = not source_prompt or (
                _prompt_signature(source_prompt) != _prompt_signature(current_prompt)
            )
            storyboard_asset["video_safe"] = _storyboard_video_safe(source_prompt)
        segment_plans.append(
            {
                "id": sg.id,
                "segment_no": sg.segment_no,
                "beat_start": sg.beat_start,
                "beat_end": sg.beat_end,
                "target_duration_s": sg.target_duration_s,
                "ratio": sg.ratio,
                "model": sg.model,
                "resolution": sg.resolution or "480P",
                "render_asset_id": sg.render_asset_id,
                "shots": [_shot_out(x) for x in sorted(sg.shots, key=lambda y: y.shot_no)],
                "camera_contract": {
                    "axis": str(cached.get("axis") or ""),
                    "blocking": str(cached.get("blocking") or ""),
                    "shots": cached.get("camera_contract") or [],
                },
                "stage_layout": cached.get("stage_layout") if isinstance(cached.get("stage_layout"), dict) else None,
                "storyboard": (
                    {
                        "layout": str(storyboard.get("layout") or ""),
                        "panel_count": int(storyboard.get("panel_count") or 0),
                        "panels": storyboard.get("panels") or [],
                        "entrance_frame": storyboard.get("entrance_frame") or {},
                        "exit_frame": storyboard.get("exit_frame") or {},
                        "clean_grid_prompt": str(storyboard.get("clean_grid_prompt") or "")[:7000],
                        "asset": storyboard_asset,
                    }
                    if storyboard
                    else None
                ),
                "p3_checklist": str(cached.get("p3_checklist") or ""),
                "p45_previs_prompt": str(cached.get("p45_previs_prompt") or ""),
                "storyboard_route": str(cached.get("storyboard_route") or "drama"),
                "plan": {
                    "text": compiled.get("text", ""),
                    "chars": compiled.get("chars", 0),
                    "sections": compiled.get("sections", []),
                    "issues": compiled.get("issues", []),
                    "shape_issues": compiled.get("shape_issues", []),
                    "qc_status": compiled.get("qc_status", "warn"),
                },
            }
        )

    return {
        "scene_id": scene_id,
        "scene_no": scene.scene_no,
        "episode_id": episode.id,
        "segment": {
            "id": seg.id,
            "segment_no": seg.segment_no,
            "beat_start": seg.beat_start,
            "beat_end": seg.beat_end,
            "target_duration_s": seg.target_duration_s,
            "ratio": seg.ratio,
            "model": seg.model,
            "resolution": seg.resolution or "480P",
            "render_asset_id": seg.render_asset_id,
        },
        "segments": segment_plans,
        "shots": segment_plans[0]["shots"],
        "plan": segment_plans[0]["plan"],
        "subjects": {
            "characters": characters_out,
            "scene": scene_out,
            "props": props_out,
        },
        "assets": asset_map,
        "pending_assets": pending_asset_map,
        "limits": {"max_segment_seconds": MAX_SEGMENT_SECONDS},
    }


# ---------------- 段缝衔接（尾帧锚定法） ----------------


def _shot_view(x: Any) -> seam_rules.SegmentShotView:
    return seam_rules.SegmentShotView(
        shot_no=int(x.shot_no or 0),
        shot_size=str(x.shot_size or ""),
        camera_view=str(x.camera_view or ""),
        camera_move=str(x.camera_move or ""),
        duration_s=float(x.duration_s or 0),
        action=str(x.action or ""),
        dialogue=str(x.dialogue or ""),
        anchor_character=str(x.anchor_character or ""),
    )


def _seg_bg_anchors(scene: ScriptScene, seg_chars: list[str]) -> dict[str, str]:
    """按场推导每名人物的背景锚点，返回 {人名: 锚点描述}。

    与 compile_segment 同口径（bg_anchors.derive_for_scene），保证段缝报告
    与编译产物一致。seg_chars 是该段在场人物（节拍角色优先）。
    """
    manual = list(scene.bg_anchor_json or []) or []
    names = seg_chars or [str(c).strip() for c in (scene.characters_json or [])]
    rows = bg_anchors_mod.derive_for_scene(
        location=_scene_space_label(scene),
        int_ext=str(scene.int_ext or ""),
        time_of_day=str(scene.time_of_day or ""),
        character_names=[str(c).strip() for c in names if str(c).strip()],
        manual=manual,
    )
    return {r["name"]: r["anchor"] for r in rows if r.get("name") and r.get("anchor")}


def _compiled_last_shot_action(seg: StoryboardSegment) -> str:
    """取该段编译缓存（seven_seg_json）里的末镜 action。

    编译产物会往末镜 action 追加「背景锚点锁定」与「D 锁收束+定格」，
    但库里的 StoryboardShot.action 字段没有被回写 —— 段缝报告若直接读
    shot.action 会永远看不到锚点锁定，S5b 就误报。
    """
    cached = seg.seven_seg_json or {}
    text = cached.get("compiled_text") or ""
    if not text:
        return ""
    # 从七段式文本里抓最后一行 [镜头N]
    for line in reversed(text.splitlines()):
        if line.startswith("[镜头"):
            return line
    return ""


async def scene_seam_report(
    session: AsyncSession, owner_id: str, scene_id: str
) -> dict[str, Any]:
    """一场之内的段缝衔接报告。

    返回相邻段的接缝关系：末镜终点景别 → 首镜起点景别、落差级数、
    接缝式别、尾帧（SEAM）登记状态、段缝质检问题。
    """
    scene = await session.get(ScriptScene, scene_id)
    if scene is None:
        raise NotFound("场次不存在", code="scene_not_found")
    episode = await session.get(ScriptEpisode, scene.episode_id)
    if episode is None:
        raise NotFound("剧集不存在", code="episode_not_found")
    project = await project_service.get_project(session, owner_id, episode.project_id)
    locks = project.locks_json or {}
    splice_mode = str(locks.get("splice_mode") or "hard_cut")

    segs = await list_segments(session, scene_id)
    if not segs:
        return {
            "scene_id": scene_id,
            "scene_no": scene.scene_no,
            "splice_mode": splice_mode,
            "seams": [],
            "segments": [],
        }

    # 各段的在场人物（取该段覆盖节拍里出现过的角色）
    beats = await session.scalars(
        select(ScriptBeat).where(ScriptBeat.scene_id == scene_id)
    )
    beat_chars: dict[int, list[str]] = {}
    for b in beats:
        beat_chars[int(b.beat_no)] = [str(c) for c in (b.characters_json or [])]

    def seg_chars(sg: StoryboardSegment) -> list[str]:
        out: list[str] = []
        for sh in sg.shots:
            for n in range(int(sh.beat_start or 0), int(sh.beat_end or 0) + 1):
                for c in beat_chars.get(n, []):
                    if c and c not in out:
                        out.append(c)
        if not out:
            out = [str(c) for c in (scene.characters_json or []) if str(c).strip()]
        return out

    # 已登记的尾帧截帧（SEAM）：target_kind='seam'，target_id=段 id
    seam_rows, _ = await asset_service.list_assets(
        session,
        project.id,
        target_kind="seam",
        limit=100,
    )
    seam_assets = {a.target_id: a for a in seam_rows if a.target_id}

    seg_out: list[dict[str, Any]] = []
    for sg in segs:
        asset = seam_assets.get(sg.id)
        seg_out.append(
            {
                "id": sg.id,
                "segment_no": sg.segment_no,
                "beat_start": sg.beat_start,
                "beat_end": sg.beat_end,
                "target_duration_s": sg.target_duration_s,
                "ratio": sg.ratio,
                "render_asset_id": sg.render_asset_id,
                "shot_count": len(sg.shots),
                "characters": seg_chars(sg),
                "bg_anchors": _seg_bg_anchors(scene, seg_chars(sg)),
                "seam_asset_id": asset.id if asset else None,
                "seam_thumb_url": asset_service.signed_urls(asset)[1] if asset else None,
            }
        )

    # 相邻段接缝
    seams: list[dict[str, Any]] = []
    for i in range(len(segs) - 1):
        prev_sg = segs[i]
        next_sg = segs[i + 1]
        prev_shots = sorted(prev_sg.shots, key=lambda x: x.shot_no)
        next_shots = sorted(next_sg.shots, key=lambda x: x.shot_no)
        if not prev_shots or not next_shots:
            continue
        prev_chars = seg_chars(prev_sg)
        next_chars = seg_chars(next_sg)
        prev_bg = _seg_bg_anchors(scene, prev_chars)
        next_bg = _seg_bg_anchors(scene, next_chars)
        # 末镜行文本：优先取编译缓存（含锚点锁定 + D 锁后缀），库里 action 没这些
        prev_last_action = _compiled_last_shot_action(prev_sg)
        seam = seam_rules.SeamView(
            prev_segment_no=int(prev_sg.segment_no or 0),
            prev_last_shot=_shot_view(prev_shots[-1]),
            prev_characters=prev_chars,
            next_segment_no=int(next_sg.segment_no or 0),
            next_first_shot=_shot_view(next_shots[0]),
            next_characters=next_chars,
            splice_mode=splice_mode,
            prev_bg_anchors=prev_bg,
            next_bg_anchors=next_bg,
            prev_last_shot_action=prev_last_action,
        )
        rep = seam_rules.seam_report(seam)
        # 尾帧登记状态：上一段的 SEAM 截帧有没有登记
        prev_asset = seam_assets.get(prev_sg.id)
        rep["seam_ready"] = bool(prev_asset)
        rep["seam_asset_id"] = prev_asset.id if prev_asset else None
        rep["seam_thumb_url"] = (
            asset_service.signed_urls(prev_asset)[1] if prev_asset else None
        )
        rep["prev_render_asset_id"] = prev_sg.render_asset_id
        seams.append(rep)

    return {
        "scene_id": scene_id,
        "scene_no": scene.scene_no,
        "splice_mode": splice_mode,
        "splice_label": next(
            (m["label"] for m in splice_modes.SPLICE_MODES if m["key"] == splice_mode),
            splice_mode,
        ),
        "splice_note": splice_modes.seam_directive(splice_mode).note,
        "segments": seg_out,
        "seams": seams,
    }


async def register_seam_frame(
    session: AsyncSession,
    owner: Any,
    project_id: str,
    segment_id: str,
    *,
    filename: str,
    mime: str,
    stream: Any,
) -> dict[str, Any]:
    """登记一段的尾帧截帧（图SEAM-{段号}）。

    尾帧锚定法第 2 步：截取上一段视频的真实末帧，作为下一段的画面依据。
    服务端不解视频 —— 抽帧在浏览器端做（`<video>` + canvas），这里只落库登记。
    """
    seg = await get_segment(session, segment_id)
    if seg.project_id != project_id:
        raise ValidationError("段不属于该项目")
    asset = await asset_service.upload_asset(
        session,
        owner,
        project_id,
        filename=filename,
        mime=mime,
        stream=stream,
        role="seam",
        name=f"段{seg.segment_no}尾帧",
        anchor_code=f"SEAM-{seg.segment_no:02d}",
        target_kind="seam",
        target_id=seg.id,
    )
    return asset_service.asset_out(asset)


# ---------------- 编译 ----------------


def _shot_to_dict(x: Any) -> dict[str, Any]:
    """ORM 镜头 → 纯 dict（编译时可改副本，不动库里的原对象）。"""
    return {
        "shot_no": x.shot_no,
        "beat_start": x.beat_start,
        "beat_end": x.beat_end,
        "duration_s": x.duration_s,
        "shot_size": x.shot_size,
        "camera_view": x.camera_view,
        "camera_move": x.camera_move,
        "anchor_character": x.anchor_character,
        "narrative_function": x.narrative_function or "",
        "expression": x.expression or "",
        "emphasis": x.emphasis or "",
        "state_before": x.state_before or "",
        "state_after": x.state_after or "",
        "action": x.action or "",
        "dialogue": x.dialogue or "",
        "tone": x.tone or "",
        "sound": x.sound or "",
        "light": x.light or "",
    }


async def compile_segment(
    session: AsyncSession, owner_id: str, segment_id: str
) -> dict[str, Any]:
    seg = await get_segment(session, segment_id)
    project = await project_service.get_project(session, owner_id, seg.project_id)
    scene = await session.get(ScriptScene, seg.scene_id)
    locks = project.locks_json or {}
    cached = seg.seven_seg_json or {}

    # 手填优先；auto_anchor_version < 2 说明旧版自动锚点还在缓存里，别当真手动值
    auto_v = int(cached.get("auto_anchor_version") or 0)
    manual_characters = cached.get("characters") if auto_v >= 2 else None
    manual_scenes = cached.get("scenes_assets") if auto_v >= 2 else None

    # 角色锚点：手填优先，否则按全剧锚点表自动生成（@CHR-001 起）
    anchors = await script_service.subject_anchors(session, seg.project_id)
    cast_by_name = {c["name"]: c for c in anchors["characters"]}
    if manual_characters:
        characters = manual_characters
    else:
        auto_chars: list[dict[str, str]] = []
        for i, name in enumerate(scene.characters_json if scene else [], 1):
            nm = str(name).strip()
            if not nm:
                continue
            anchor = anchors["by_character"].get(nm, f"@CHR-{i:03d}")
            desc = str((cast_by_name.get(nm) or {}).get("desc") or "")
            auto_chars.append(
                {"anchor": anchor, "desc": f"{nm}：{desc}" if desc else f"{nm}（在场）"}
            )
        characters = auto_chars

    # 场景资产（@SCN / @PRP）：子场景负责当前可执行空间，母场景补充共享拓扑。
    # 两者不能折叠，否则 H3 只看到整栋/整层的泛化环境，当前场次的桌椅、入口和
    # 摄影区域就会漂移。
    parent_scene_key = _scene_anchor_key(scene)
    view_scene_key = _scene_asset_key(scene)
    parent_scene_anchor = anchors["by_scene"].get(parent_scene_key, "")
    view_scene_anchor = anchors.get("by_scene_view", {}).get(view_scene_key, "")
    scene_anchor = view_scene_anchor or parent_scene_anchor
    if manual_scenes:
        scenes_assets = manual_scenes
    else:
        scenes_assets = []
        if parent_scene_anchor and parent_scene_anchor != scene_anchor:
            scenes_assets.append(
                {
                    "anchor": parent_scene_anchor,
                    "desc": f"母场景 {parent_scene_key}：锁定共享拓扑、材质、光线与子区连接",
                }
            )
        scenes_assets.extend([
            {
                "anchor": p["anchor"],
                "desc": f"{p['name']}：{p['desc']}" if p.get("desc") else p["name"],
            }
            for p in anchors["props"]
            if scene is not None and int(p.get("scene_no") or 0) == int(scene.scene_no or 0)
        ])

    raw_blocking = cached.get("blocking")
    if isinstance(raw_blocking, dict):
        blocking = dict(raw_blocking)
    elif isinstance(raw_blocking, str) and raw_blocking.strip():
        # 技能分镜的 scene_plan.blocking 是导演文字；七段式编译器使用结构化站位。
        # 把导演文字保留为一条站位声明，再由背景锚点补齐逐人 positions。
        blocking = {"positions": [raw_blocking.strip()]}
    else:
        blocking = {}

    # ---- 背景锚点锁：站位声明自动带锚点（人相对背景不动） ----
    # 权威：segment-splicing.md §背景锚点锁 —— 站位声明每人绑定身后最可辨识背景物，
    # 禁「背景不变」泛化词。手填 blocking.positions 优先；没手填才自动生成。
    bg_manual = list(scene.bg_anchor_json if scene else []) or []
    bg_anchors = bg_anchors_mod.derive_for_scene(
        location=_scene_space_label(scene),
        int_ext=str(scene.int_ext or "") if scene else "",
        time_of_day=str(scene.time_of_day or "") if scene else "",
        character_names=[str(c).strip() for c in (scene.characters_json or []) if str(c).strip()],
        manual=bg_manual,
    )
    # 补人物 desc（cast 设定）进 anchors，供 blocking_lines 拼接
    for a in bg_anchors:
        nm = a["name"]
        a["desc"] = str((cast_by_name.get(nm) or {}).get("desc") or "")
    if not (blocking.get("positions") or []) and bg_anchors:
        blocking = {**blocking, "positions": bg_anchors_mod.blocking_lines(bg_anchors)}

    # ---- D 锁：段缝衔接四模式真正生效 ----
    # 选了就必须体现在画面里：① 末镜加收束+定格 ②③④ 段缝换机位。
    # 规则本身不写进正文（技能铁律 C12），只在编译期翻译成画面语言。
    splice_mode = str(locks.get("splice_mode") or "hard_cut")
    directive = splice_modes.seam_directive(splice_mode)

    compile_shots = [_shot_to_dict(x) for x in sorted(seg.shots, key=lambda y: y.shot_no)]
    directive_note = ""
    if compile_shots:
        last = compile_shots[-1]
        # 背景锚点锁定先行（末镜行写「背景锚点：…，方位与比例不变」）
        # 再叠加 D 锁收束+定格后缀 —— 顺序：动作 → 锚点锁定 → 收束定格
        if bg_anchors:
            bg_mode = {
                "last_frame_hold": "hold",
                "hard_cut": "cut",
                "empty_shot": "empty",
                "creative": "creative",
            }.get(splice_mode, "cut")
            bg_suffix = bg_anchors_mod.last_shot_suffix(bg_anchors, mode=bg_mode)
            if bg_suffix:
                last["action"] = (
                    f"{last.get('action') or ''}；{bg_suffix}"
                ).strip("；")
        if directive.last_shot_suffix:
            last["action"] = (
                f"{last.get('action') or ''}；{directive.last_shot_suffix}"
            ).strip("；")
            directive_note = directive.note

    result = seven_seg.compile_segment(
        segment=seg,
        shots=compile_shots,
        locks=locks,
        scene=scene,
        characters=characters,
        scenes_assets=scenes_assets,
        blocking=blocking,
        sound_design=str(cached.get("sound_design") or ""),
        style_phrase=str(locks.get("style_phrase") or ""),
        model_version=seg.model or str(locks.get("model_version") or ""),
        scene_anchor=scene_anchor,
    )
    payload = result.to_dict()

    # 编译即质检：机位 + 七段式形制 一起出
    shot_issues = camera_rules.validate_shots(seg.shots, float(seg.target_duration_s))
    text_issues = [
        camera_rules.Issue(
            rule=str(i.get("rule", "M8")),
            severity=i.get("severity", "warn"),
            message=str(i.get("message", "")),
            hint=str(i.get("hint", "")),
        )
        for i in payload["issues"]
    ]
    issues = shot_issues + text_issues
    payload["shape_issues"] = seven_seg.check_shape(payload["text"])
    # 机位问题（M1~M6）也要进 issues —— 不然调用方只看到字数问题，看不到「这段镜头有问题」
    payload["text_issues"] = text_issues
    payload["issues"] = issues
    payload["qc_status"] = camera_rules.worst_severity(issues)
    # D 锁信息：选了哪个模式、末镜加了什么、给用户的说明
    payload["splice_mode"] = splice_mode
    payload["splice_directive"] = {
        "mode": splice_mode,
        "label": next(
            (m["label"] for m in splice_modes.SPLICE_MODES if m["key"] == splice_mode), ""
        ),
        "note": directive.note or directive_note,
        "last_shot_suffix": directive.last_shot_suffix,
        "require_camera_change": directive.require_camera_change,
        "need_empty_shot": directive.need_empty_shot,
    }
    # 背景锚点锁：本段每名人物的身后背景物（前端展示 + 跨段比对）
    payload["bg_anchors"] = [
        {"name": a["name"], "anchor": a["anchor"], "light": a.get("light", "")}
        for a in bg_anchors
    ]

    # 回写缓存：自动锚点不写进 characters/scenes_assets（那两栏留给手填），
    # 只留编译产物 + 版本号，这样剧本改了锚点表能自动跟上。
    locked_seg = await session.scalar(
        select(StoryboardSegment)
        .where(StoryboardSegment.id == seg.id)
        .options(selectinload(StoryboardSegment.shots))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_seg is None:
        raise NotFound("段不存在", code="segment_not_found")
    locked_seg.qc_status = payload["qc_status"]
    latest_cached = dict(locked_seg.seven_seg_json or {})
    keep = {
        k: v
        for k, v in latest_cached.items()
        if auto_v >= 2 or k not in ("characters", "scenes_assets")
    }
    keep["auto_anchor_version"] = 2
    keep["compiled_text"] = payload["text"]
    keep["chars"] = payload["chars"]
    locked_seg.seven_seg_json = keep
    await session.commit()

    return payload


async def qc_segment(session: AsyncSession, segment_id: str) -> dict[str, Any]:
    seg = await get_segment(session, segment_id)
    issues = camera_rules.validate_shots(seg.shots, float(seg.target_duration_s))
    status = camera_rules.worst_severity(issues)
    if seg.qc_status != status:
        seg.qc_status = status
        await session.commit()
    return {
        "segment_id": seg.id,
        "segment_no": seg.segment_no,
        "qc_status": status,
        "issues": [i.to_dict() for i in issues],
        "counts": {
            "fail": sum(1 for i in issues if i.severity == "fail"),
            "warn": sum(1 for i in issues if i.severity == "warn"),
            "info": sum(1 for i in issues if i.severity == "info"),
        },
    }


async def project_of_segment(session: AsyncSession, segment_id: str) -> Project:
    seg = await get_segment(session, segment_id)
    project = await session.get(Project, seg.project_id)
    if project is None:
        raise NotFound("项目不存在")
    return project
