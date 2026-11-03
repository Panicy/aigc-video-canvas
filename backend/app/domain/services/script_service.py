"""剧本服务：集 / 场 / 节的 CRUD 与整集批量写入。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domain.models.script import ScriptBeat, ScriptEpisode, ScriptScene
from app.domain.services import lock_service
from app.errors import NotFound, ValidationError

BEAT_KINDS = {"action", "dialogue", "emotion"}


# ---------------- 读 ----------------


async def list_episodes(session: AsyncSession, project_id: str) -> list[ScriptEpisode]:
    rows = await session.scalars(
        select(ScriptEpisode)
        .where(ScriptEpisode.project_id == project_id)
        .order_by(ScriptEpisode.episode_no)
    )
    return list(rows)


async def get_episode_detail(
    session: AsyncSession, project_id: str, episode_id: str
) -> ScriptEpisode:
    stmt = (
        select(ScriptEpisode)
        .where(ScriptEpisode.id == episode_id)
        .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
    )
    if project_id:
        stmt = stmt.where(ScriptEpisode.project_id == project_id)
    episode = await session.scalar(stmt)
    if episode is None:
        raise NotFound("分集不存在", code="episode_not_found")
    return episode


# ---------------- 写 ----------------


def _require_text(value: Any, field: str) -> str:
    if value is None:
        return ""
    return str(value).strip()


async def create_episode(
    session: AsyncSession,
    owner_id: str,
    project_id: str,
    *,
    episode_no: int,
    title: str = "",
    logline: str = "",
    target_duration_s: int = 0,
) -> ScriptEpisode:
    # 硬门槛：七锁未齐不许建集
    await lock_service.ensure_locked(session, owner_id, project_id)

    exists = await session.scalar(
        select(ScriptEpisode.id).where(
            ScriptEpisode.project_id == project_id,
            ScriptEpisode.episode_no == episode_no,
        )
    )
    if exists:
        raise ValidationError(
            f"第 {episode_no} 集已存在",
            code="episode_exists",
            hint="用 upsert_episode 覆盖写入，或换一个集号",
        )

    episode = ScriptEpisode(
        project_id=project_id,
        episode_no=episode_no,
        title=title.strip(),
        logline=logline.strip(),
        target_duration_s=target_duration_s,
    )
    session.add(episode)
    await session.commit()
    await session.refresh(episode)
    return episode


async def _upsert_scene(
    session: AsyncSession, episode_id: str, payload: dict[str, Any]
) -> ScriptScene:
    scene_no = int(payload.get("scene_no") or 0)
    if scene_no <= 0:
        raise ValidationError(
            "场的 scene_no 必须从 1 开始", detail={"field": "scene_no"}
        )

    scene = await session.scalar(
        select(ScriptScene).where(
            ScriptScene.episode_id == episode_id, ScriptScene.scene_no == scene_no
        )
    )
    if scene is None:
        scene = ScriptScene(episode_id=episode_id, scene_no=scene_no)
        session.add(scene)

    scene.location = _require_text(payload.get("location"), "location")[:128]
    scene.time_of_day = _require_text(payload.get("time_of_day"), "time_of_day")[:32]
    scene.int_ext = _require_text(payload.get("int_ext"), "int_ext")[:8] or "内景"
    scene.source_start_s = max(0, int(payload.get("source_start_s") or 0))
    scene.source_end_s = max(0, int(payload.get("source_end_s") or 0))
    if scene.source_end_s <= scene.source_start_s:
        scene.source_start_s = scene.source_end_s = 0
    scene.asset_location = str(payload.get("asset_location") or "")[:128]
    scene.asset_zone = str(payload.get("asset_zone") or "")[:128]
    scene.asset_description = str(payload.get("asset_description") or "")[:8000]
    scene.dramatic_goal = _require_text(payload.get("dramatic_goal"), "dramatic_goal")
    scene.power_geometry = _require_text(payload.get("power_geometry"), "power_geometry")
    if payload.get("asset_prompt") is not None:
        scene.asset_prompt = _require_text(payload.get("asset_prompt"), "asset_prompt")
    chars = payload.get("characters") or []
    if not isinstance(chars, list):
        raise ValidationError("characters 必须是数组")
    scene.characters_json = [str(c).strip() for c in chars if str(c).strip()]
    scene.status = _require_text(payload.get("status"), "status")[:16] or "draft"

    await session.flush()
    return scene


async def _upsert_beat(
    session: AsyncSession, scene_id: str, payload: dict[str, Any]
) -> ScriptBeat:
    beat_no = int(payload.get("beat_no") or 0)
    if beat_no <= 0:
        raise ValidationError("节拍的 beat_no 必须从 1 开始")

    kind = _require_text(payload.get("kind"), "kind") or "action"
    if kind not in BEAT_KINDS:
        raise ValidationError(
            f"未知的节拍类型：{kind}",
            detail={"valid_values": sorted(BEAT_KINDS), "beat_no": beat_no},
            hint="kind 只能是 action / dialogue / emotion",
        )

    beat = await session.scalar(
        select(ScriptBeat).where(
            ScriptBeat.scene_id == scene_id, ScriptBeat.beat_no == beat_no
        )
    )
    if beat is None:
        beat = ScriptBeat(scene_id=scene_id, beat_no=beat_no)
        session.add(beat)

    beat.kind = kind
    beat.dialogue = _require_text(payload.get("dialogue"), "dialogue")
    beat.action = _require_text(payload.get("action"), "action")
    beat.stage_note = _require_text(payload.get("stage_note"), "stage_note")
    beat.tone = _require_text(payload.get("tone"), "tone")[:32]
    chars = payload.get("characters") or []
    beat.characters_json = [str(c).strip() for c in chars if str(c).strip()] if isinstance(chars, list) else []

    est = payload.get("est_seconds")
    if est in (None, ""):
        # 按台词 3.5~6 字/秒倒推（技能 F 铁律）
        n = len(beat.dialogue)
        beat.est_seconds = max(1, round(n / 4.5)) if n else 2
    else:
        beat.est_seconds = max(0, int(est))

    await session.flush()
    return beat


async def upsert_episode(
    session: AsyncSession,
    owner_id: str,
    project_id: str,
    payload: dict[str, Any],
) -> ScriptEpisode:
    """整集批量写入。按 episode_no / scene_no / beat_no 幂等覆盖，多余的删除。

    WorkBuddy 的 Agent 拿到技能产出的是一整集，逐个字段调太慢也易漏，
    所以这里是「一次落一整块」的入口。
    """
    await lock_service.ensure_locked(session, owner_id, project_id)

    episode_no = int(payload.get("episode_no") or 0)
    if episode_no <= 0:
        raise ValidationError("episode_no 必须从 1 开始")

    episode = await session.scalar(
        select(ScriptEpisode).where(
            ScriptEpisode.project_id == project_id,
            ScriptEpisode.episode_no == episode_no,
        )
    )
    if episode is None:
        episode = ScriptEpisode(project_id=project_id, episode_no=episode_no)
        session.add(episode)

    episode.title = _require_text(payload.get("title"), "title")[:128]
    episode.logline = _require_text(payload.get("logline"), "logline")
    if payload.get("target_duration_s") is not None:
        episode.target_duration_s = max(0, int(payload["target_duration_s"]))
    if payload.get("status"):
        episode.status = str(payload["status"])[:16]
    # 角色 / 道具设定：整块覆盖（和场、节拍一样是"我给的这份就是全部"的语义）。
    # 传 None 表示这次不动它 —— 只改台词的场景不该把角色设定清空。
    if isinstance(payload.get("cast"), list):
        episode.cast_json = [x for x in payload["cast"] if isinstance(x, dict)][:80]
    if isinstance(payload.get("props"), list):
        episode.props_json = [x for x in payload["props"] if isinstance(x, dict)][:120]

    await session.flush()

    # 没传 scenes 就不动场和节拍。否则「只想改角色设定」的局部调用
    # 会因为 scenes_payload 为空把整集剧本清空 —— 一个静默的灾难。
    if "scenes" not in payload:
        await session.commit()
        return await get_episode_detail(session, project_id, episode.id)

    scenes_payload = payload.get("scenes") or []
    if not isinstance(scenes_payload, list):
        raise ValidationError("scenes 必须是数组")

    # 有场次 = 这集已经有正文了。调用方（智能体的 upsert_episode / save_script）
    # 常常不传 status，如果这里不主动升级，正文写进去了 status 还挂着 'outline'，
    # 剧本页和 /script-status 都会把它当成「只有大纲、还没写正文」——用户看到的就是"写了却看不到"。
    if scenes_payload and not payload.get("status") and episode.status == "outline":
        episode.status = "draft"

    kept_scene_nos: set[int] = set()
    kept_beat_nos: dict[str, set[int]] = {}

    for sp in scenes_payload:
        scene = await _upsert_scene(session, episode.id, sp)
        kept_scene_nos.add(scene.scene_no)

        beats_payload = sp.get("beats") or []
        if not isinstance(beats_payload, list):
            raise ValidationError(f"第{scene.scene_no}场的 beats 必须是数组")
        kept = kept_beat_nos.setdefault(scene.id, set())
        for bp in beats_payload:
            beat = await _upsert_beat(session, scene.id, bp)
            kept.add(beat.beat_no)

        # 删除该场多余的节拍
        stale = await session.scalars(
            select(ScriptBeat).where(ScriptBeat.scene_id == scene.id)
        )
        for b in stale:
            if b.beat_no not in kept:
                await session.delete(b)

    # 删除该集多余的场
    old_scenes = await session.scalars(
        select(ScriptScene).where(ScriptScene.episode_id == episode.id)
    )
    for sc in old_scenes:
        if sc.scene_no not in kept_scene_nos:
            await session.delete(sc)

    await session.commit()
    return await get_episode_detail(session, project_id, episode.id)


async def delete_episode(
    session: AsyncSession, project_id: str, episode_id: str
) -> None:
    episode = await get_episode_detail(session, project_id, episode_id)
    await session.delete(episode)
    await session.commit()


async def clear_outline(session: AsyncSession, project_id: str) -> int:
    """删掉所有只有大纲的集（status='outline'），返回删了几集。

    有正文的集一律保留 —— 清大纲不等于清剧本，正文是花了时间和 token 的值钱东西。
    """
    rows = (
        await session.scalars(
            select(ScriptEpisode)
            .where(
                ScriptEpisode.project_id == project_id,
                ScriptEpisode.status == "outline",
            )
            .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
        )
    ).all()
    for row in list(rows):
        await session.delete(row)
    await session.commit()
    return len(rows)


async def delete_episode_by_no(
    session: AsyncSession, project_id: str, episode_no: int
) -> str | None:
    """按集号删一整集（含场与节拍）。返回被删那集的标题，没这集返回 None。

    给「这一集写废了、要整集重来」用。场和节拍必须预加载 ——
    异步 session 里懒加载会直接抛 MissingGreenlet。
    """
    row = await session.scalar(
        select(ScriptEpisode)
        .where(
            ScriptEpisode.project_id == project_id,
            ScriptEpisode.episode_no == int(episode_no),
        )
        .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
    )
    if row is None:
        return None
    title = row.title
    await session.delete(row)
    await session.commit()
    return title


async def beat_stats(session: AsyncSession, episode_id: str) -> dict[str, Any]:
    """该集的节拍总览：总节拍数、总估时。"""
    scenes = await session.scalars(
        select(ScriptScene)
        .where(ScriptScene.episode_id == episode_id)
        .options(selectinload(ScriptScene.beats))
    )
    total_beats = 0
    total_seconds = 0
    for sc in scenes:
        total_beats += len(sc.beats)
        total_seconds += sum(b.est_seconds or 0 for b in sc.beats)
    return {"scenes": len(list(scenes)), "beats": total_beats, "est_seconds": total_seconds}


# ---------------- 设定锚点（人物 / 场景 / 道具） ----------------

CHARACTER_PREFIX = "@CHR-"
SCENE_PREFIX = "@SCN-"
PROP_PREFIX = "@PRP-"


async def subject_anchors(session: AsyncSession, project_id: str) -> dict[str, Any]:
    """全剧设定锚点表 —— 设定图与七段式之间的粘合剂。

    锚点码是「设定的图」和「投喂稿」之间唯一的连接键：
      生成的设定图  asset.anchor_code = "@CHR-001"
      七段式 段3【核心人物】写 "@CHR-001 林小满：…"
    两边码一致，模型才知道「这张脸就是这个人」；不一致就只是各说各话。

    编号按**首次出现顺序**（第 1 集的人物小传顺序 → 场景按场号 → 道具按清单顺序），
    后续集出现的新角色往后排。全项目唯一、跨集稳定、刷新不变。
    """
    eps = list(
        await session.scalars(
            select(ScriptEpisode)
            .where(ScriptEpisode.project_id == project_id)
            .order_by(ScriptEpisode.episode_no)
            .options(selectinload(ScriptEpisode.scenes))
        )
    )

    characters: list[dict[str, Any]] = []
    scenes: list[dict[str, Any]] = []
    scene_views: list[dict[str, Any]] = []
    props: list[dict[str, Any]] = []
    c_seen: set[str] = set()
    s_seen: set[str] = set()
    sv_seen: set[str] = set()
    scene_view_counts: dict[str, int] = {}
    p_seen: set[str] = set()

    for ep in eps:
        for c in ep.cast_json or []:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            if not name:
                continue
            if name in c_seen:
                next(
                    item for item in characters if item["name"] == name
                )["episodes"].append(ep.episode_no)
                continue
            c_seen.add(name)
            characters.append(
                {
                    "name": name,
                    "anchor": f"{CHARACTER_PREFIX}{len(characters) + 1:03d}",
                    "role": str(c.get("role") or ""),
                    "desc": str(c.get("desc") or ""),
                    "prompt": str(c.get("prompt") or ""),
                    "episodes": [ep.episode_no],
                }
            )
        for sc in ep.scenes:
            loc = str(sc.asset_location or sc.location or "").strip()
            if not loc:
                continue
            if loc in s_seen:
                scene_item = next(item for item in scenes if item["location"] == loc)
                if ep.episode_no not in scene_item["episodes"]:
                    scene_item["episodes"].append(ep.episode_no)
            else:
                s_seen.add(loc)
                scene_item = {
                    "location": loc,
                    "anchor": f"{SCENE_PREFIX}{len(scenes) + 1:03d}",
                    "int_ext": str(sc.int_ext or ""),
                    "time_of_day": str(sc.time_of_day or ""),
                    "desc": str(sc.asset_description or ""),
                    "episodes": [ep.episode_no],
                }
                scenes.append(scene_item)
            # A parent scene plate freezes the shared building topology/material/light, while
            # an authored location plate freezes the exact playable zone used by this scene.
            # Keep both identities: collapsing "公司体验厅" into "公司办公区" made H3 receive
            # a generic office plate without the mahjong table, entrances or blocking area.
            view_location = str(sc.location or loc).strip()
            if view_location in sv_seen:
                view_item = next(
                    item for item in scene_views if item["location"] == view_location
                )
                if ep.episode_no not in view_item["episodes"]:
                    view_item["episodes"].append(ep.episode_no)
                continue
            sv_seen.add(view_location)
            parent_anchor = scene_item["anchor"]
            if view_location == loc:
                view_anchor = parent_anchor
            else:
                scene_view_counts[loc] = scene_view_counts.get(loc, 0) + 1
                view_anchor = f"{parent_anchor}-V{scene_view_counts[loc]:02d}"
            scene_views.append(
                {
                    "location": view_location,
                    "asset_location": loc,
                    "zone": str(sc.asset_zone or ""),
                    "anchor": view_anchor,
                    "int_ext": str(sc.int_ext or ""),
                    "time_of_day": str(sc.time_of_day or ""),
                    "desc": str(sc.asset_description or ""),
                    "episodes": [ep.episode_no],
                }
            )
        for p in ep.props_json or []:
            if not isinstance(p, dict):
                continue
            name = str(p.get("name") or "").strip()
            if not name:
                continue
            if name in p_seen:
                prop_item = next(item for item in props if item["name"] == name)
                if ep.episode_no not in prop_item["episodes"]:
                    prop_item["episodes"].append(ep.episode_no)
                continue
            p_seen.add(name)
            props.append(
                {
                    "name": name,
                    "anchor": f"{PROP_PREFIX}{len(props) + 1:03d}",
                    "desc": str(p.get("desc") or ""),
                    "prompt": str(p.get("prompt") or ""),
                    "scene_no": int(p.get("scene_no") or 0),
                    "episodes": [ep.episode_no],
                }
            )

    return {
        "characters": characters,
        "scenes": scenes,
        "scene_views": scene_views,
        "props": props,
        "by_character": {c["name"]: c["anchor"] for c in characters},
        "by_scene": {s["location"]: s["anchor"] for s in scenes},
        "by_scene_view": {s["location"]: s["anchor"] for s in scene_views},
        "by_prop": {p["name"]: p["anchor"] for p in props},
    }


def subject_target_anchor_map(anchors: dict[str, Any]) -> dict[str, str]:
    """Map stable subject target ids to the current canonical seven-section anchors.

    Historical assets may still carry name-based anchors such as
    ``@SCN-公司体验厅``. Their target id is stable, so it is the reliable identity
    used to recover and normalize them to ``@SCN-001-V01``.
    """
    from app.domain.services.subject_prompt_service import subject_id

    result: dict[str, str] = {}
    for kind, key in (
        ("character", "characters"),
        ("scene", "scenes"),
        ("scene", "scene_views"),
        ("prop", "props"),
    ):
        for item in anchors.get(key) or []:
            name = str(item.get("name") or item.get("location") or "").strip()
            anchor = str(item.get("anchor") or "").strip()
            if name and anchor:
                result[subject_id(kind, name)] = anchor
    return result


__all__ = [
    "list_episodes",
    "get_episode_detail",
    "create_episode",
    "upsert_episode",
    "delete_episode",
    "beat_stats",
    "subject_anchors",
    "subject_target_anchor_map",
]
