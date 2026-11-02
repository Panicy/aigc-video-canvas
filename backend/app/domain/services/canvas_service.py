"""画布服务：CRUD、乐观锁保存、版本快照、ToonFlow 导入、从分集生成。

版本策略刻意简单：**保存前把旧版存一份**，最多 20 份。
不做增量 diff —— 一份画布 200KB，20 份也就 4MB，比实现一个 CRDT 划算得多。
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.base import utcnow
from app.domain import camera_rules, canvas_schema as cs, script_parser
from app.domain.models.asset import Asset
from app.domain.models.canvas import Canvas, CanvasVersion
from app.domain.models.pricing import PriceRule
from app.domain.models.project import Project
from app.domain.models.script import ScriptEpisode, ScriptScene
from app.domain.models.user import AppUser
from app.domain.services import (
    asset_service,
    project_service,
    script_service,
    storyboard_service,
    subject_prompt_service,
)
from app.errors import Conflict, NotFound, ValidationError
from app.logging import get_logger

log = get_logger(__name__)

MAX_VERSIONS = 20


def canvas_out(c: Canvas, *, with_doc: bool = False) -> dict[str, Any]:
    data = {
        "id": c.id,
        "project_id": c.project_id,
        "name": c.name,
        "head_revision": c.head_revision,
        "node_count": c.node_count,
        "edge_count": c.edge_count,
        "origin": c.origin,
        "last_saved_at": c.last_saved_at.isoformat() if c.last_saved_at else None,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
    }
    if with_doc:
        data["doc"] = c.doc_json or cs.blank_doc()
    return data


async def price_map(session: AsyncSession) -> dict[str, int]:
    """给画布节点估价用的扁平价格表。"""
    rows = list(await session.scalars(select(PriceRule).where(PriceRule.enabled.is_(True))))
    out: dict[str, int] = {}
    for r in rows:
        if r.kind == "video":
            out[f"video:{r.tier}"] = int(r.points)
        else:
            out[f"image:{r.model}:{r.tier}"] = int(r.points)
    return out


def attach_estimate(doc: dict[str, Any], prices: dict[str, int]) -> dict[str, Any]:
    """在返回给前端的 doc 里给每个节点补 estimate。不改库。"""
    for n in doc.get("nodes") or []:
        n["estimate"] = cs.estimate_node(n, prices)
    return doc


async def list_canvases(session: AsyncSession, user: AppUser, project_id: str) -> list[Canvas]:
    await project_service.get_project(session, user.id, project_id)
    return list(
        await session.scalars(
            select(Canvas)
            .where(Canvas.project_id == project_id, Canvas.owner_id == user.id)
            .order_by(Canvas.updated_at.desc())
        )
    )


async def get_owned(session: AsyncSession, user: AppUser, canvas_id: str) -> Canvas:
    c = await session.get(Canvas, canvas_id)
    if c is None or c.owner_id != user.id:
        raise NotFound("画布不存在", detail={"canvas_id": canvas_id})
    return c


async def create_canvas(
    session: AsyncSession,
    user: AppUser,
    project_id: str,
    *,
    name: str = "画布",
    doc: dict[str, Any] | None = None,
    origin: str = "blank",
    note: str = "created",
) -> Canvas:
    await project_service.get_project(session, user.id, project_id)
    normalized, issues = cs.normalize_doc(doc or cs.blank_doc())
    if issues:
        log.info("新建画布有 %s 条规范化提示", len(issues))

    canvas = Canvas(
        project_id=project_id,
        owner_id=user.id,
        name=(name or "画布")[:128],
        doc_json=normalized,
        head_revision=1,
        node_count=len(normalized["nodes"]),
        edge_count=len(normalized["edges"]),
        origin=origin,
        last_saved_at=utcnow(),
    )
    session.add(canvas)
    await session.flush()
    await _snapshot(session, canvas, note=note, created_by=user.id)  # v1 = 初始内容
    await session.commit()
    await session.refresh(canvas)
    return canvas


async def save_canvas(
    session: AsyncSession,
    user: AppUser,
    canvas_id: str,
    *,
    doc: dict[str, Any],
    base_revision: int | None = None,
    note: str = "",
) -> tuple[Canvas, list[str]]:
    """保存。base_revision 不匹配就抛 409，并把最新版本带回去。"""
    canvas = await get_owned(session, user, canvas_id)

    if base_revision is not None and int(base_revision) != canvas.head_revision:
        raise Conflict(
            "画布已被别处修改，你的改动没有覆盖上去",
            detail={
                "your_base_revision": int(base_revision),
                "current_revision": canvas.head_revision,
                "latest": canvas_out(canvas, with_doc=True),
            },
            hint="拉最新版本重看，或强制覆盖（base_revision 传当前版本号）",
        )

    # strict：结构不对就报错，绝不用空文档覆盖用户的画布
    try:
        normalized, issues = cs.normalize_doc(doc, strict=True)
    except ValueError as exc:
        raise ValidationError(f"画布文档结构不合法：{exc}") from exc

    canvas.doc_json = normalized
    canvas.head_revision += 1
    canvas.node_count = len(normalized["nodes"])
    canvas.edge_count = len(normalized["edges"])
    canvas.last_saved_at = utcnow()
    # 快照在「保存后」存，记录的是新版本的内容 ——
    # 这样每个版本号都能还原，不存在"某一版没人存"的空洞
    await _snapshot(session, canvas, note=note or "auto", created_by=user.id)

    await session.commit()
    await session.refresh(canvas)
    return canvas, issues


async def _snapshot(
    session: AsyncSession, canvas: Canvas, *, note: str, created_by: str | None
) -> None:
    """给当前 revision 留一份快照，然后裁到 MAX_VERSIONS 份。

    **每个 revision 都留**，不做内容去重。理由：去重会产生"版本号存在但快照缺失"，
    点「恢复 v2」直接 404 —— 那比多存几份更让人困惑。
    噪音由前端 debounce（2.5s）控制，上限 20 份即"最近 20 版"。
    """
    session.add(
        CanvasVersion(
            canvas_id=canvas.id,
            revision=canvas.head_revision,
            doc_json=canvas.doc_json,
            node_count=canvas.node_count,
            edge_count=canvas.edge_count,
            note=note[:160],
            created_by=created_by,
        )
    )
    await session.flush()

    stale = list(
        await session.scalars(
            select(CanvasVersion.id)
            .where(CanvasVersion.canvas_id == canvas.id)
            .order_by(CanvasVersion.revision.desc())
            .offset(MAX_VERSIONS)
        )
    )
    if stale:
        await session.execute(delete(CanvasVersion).where(CanvasVersion.id.in_(stale)))


async def list_versions(
    session: AsyncSession, user: AppUser, canvas_id: str
) -> list[dict[str, Any]]:
    await get_owned(session, user, canvas_id)
    rows = await session.scalars(
        select(CanvasVersion)
        .where(CanvasVersion.canvas_id == canvas_id)
        .order_by(CanvasVersion.revision.desc())
    )
    return [
        {
            "revision": v.revision,
            "node_count": v.node_count,
            "edge_count": v.edge_count,
            "note": v.note,
            "created_at": v.created_at.isoformat(),
        }
        for v in rows
    ]


async def get_version(
    session: AsyncSession, user: AppUser, canvas_id: str, revision: int
) -> dict[str, Any]:
    await get_owned(session, user, canvas_id)
    v = await session.scalar(
        select(CanvasVersion).where(
            CanvasVersion.canvas_id == canvas_id, CanvasVersion.revision == revision
        )
    )
    if v is None:
        raise NotFound("该版本不存在", detail={"revision": revision})
    return {
        "revision": v.revision,
        "note": v.note,
        "created_at": v.created_at.isoformat(),
        "doc": v.doc_json or cs.blank_doc(),
    }


async def restore_version(
    session: AsyncSession, user: AppUser, canvas_id: str, revision: int
) -> Canvas:
    """恢复旧版 = 把旧 doc 当新内容保存一次（历史仍可回溯）。"""
    canvas = await get_owned(session, user, canvas_id)
    v = await session.scalar(
        select(CanvasVersion).where(
            CanvasVersion.canvas_id == canvas_id, CanvasVersion.revision == revision
        )
    )
    if v is None:
        raise NotFound("该版本不存在", detail={"revision": revision})

    doc, _ = cs.normalize_doc(v.doc_json)
    canvas.doc_json = doc
    canvas.head_revision += 1
    canvas.node_count = len(doc["nodes"])
    canvas.edge_count = len(doc["edges"])
    canvas.last_saved_at = utcnow()
    # 恢复也是一次写入，同样留档，方便再退回来
    await _snapshot(
        session, canvas, note=f"restored from v{revision}", created_by=user.id
    )
    await session.commit()
    await session.refresh(canvas)
    return canvas


async def delete_canvas(session: AsyncSession, user: AppUser, canvas_id: str) -> None:
    canvas = await get_owned(session, user, canvas_id)
    await session.delete(canvas)
    await session.commit()


# ---------------- 导入 / 从分集生成 ----------------


async def import_toonflow(
    session: AsyncSession,
    user: AppUser,
    project_id: str,
    raw: dict[str, Any],
    *,
    name: str = "",
) -> tuple[Canvas, dict[str, Any]]:
    doc, report = cs.import_toonflow(raw)
    canvas = await create_canvas(
        session,
        user,
        project_id,
        name=name or "导入的画布",
        doc=doc,
        origin="toonflow_import",
        note="import toonflow",
    )
    return canvas, report


def _episode_text_data(episode: ScriptEpisode, scenes: list[Any]) -> dict[str, Any]:
    """剧本节点正文使用可再次解析的正式剧本格式，支持画布回写。"""
    lines = [f"# 第 {episode.episode_no} 集｜{episode.title}", ""]
    if episode.logline:
        lines += [f"本集梗概：{episode.logline}", ""]
    for sc in scenes:
        scene_bits = [sc.int_ext or "内景", sc.location or "未命名场景"]
        if sc.time_of_day:
            scene_bits.append(sc.time_of_day)
        source_start_s = int(getattr(sc, "source_start_s", 0) or 0)
        source_end_s = int(getattr(sc, "source_end_s", 0) or 0)
        source_range = (
            f"（{source_start_s}—{source_end_s}秒）"
            if source_end_s > source_start_s
            else ""
        )
        lines.append(f"## 第 {sc.scene_no} 场：{'·'.join(scene_bits)}{source_range}")
        if sc.dramatic_goal:
            lines.append(f"▲ 戏剧目标：{sc.dramatic_goal}")
        for b in sorted(sc.beats, key=lambda x: x.beat_no) if sc.beats else []:
            who = "、".join(b.characters_json or []) if b.characters_json else ""
            body = b.dialogue or b.action or ""
            if b.kind == "dialogue" and who:
                note = f"（{b.stage_note}）" if b.stage_note else ""
                lines.append(f"{who}{note}：{body}")
            elif body:
                lines.append(f"▲ {body}")
        lines.append("")
    return {
        "title": f"第 {episode.episode_no} 集 · {episode.title}",
        "content": "\n".join(lines).strip(),
        "source": "episode",
        "episode_id": episode.id,
    }


def _segment_video_data(seg: Any, ratio: str) -> dict[str, Any]:
    """一段 → 视频节点参数。prompt 由镜头机位 + 动作拼成，可直接送去生成。"""
    prompt_bits = []
    for sh in sorted(seg.shots, key=lambda x: x.shot_no):
        head = f"{sh.shot_size}·{sh.camera_view}·{sh.camera_move}"
        body = (sh.action or "").lstrip()
        # 「空镜：」是给质检看的标记，别让它原样夹进 prompt 里变成
        # 「全景·正面0°·固定：空镜：……」这种叠字，转成镜头属性
        tag = ""
        if body.startswith("空镜"):
            body = body[2:].lstrip("：: 　").strip()
            tag = "·空镜"
        line = f"{head}{tag}：{body}" if body else f"{head}{tag}"
        # 台词必须进 prompt：只取 action 的话，改台词不会让画布过期，
        # 用户改完一看画布没变还以为没保存。H3 的台词按它认的格式标。
        if (sh.dialogue or "").strip():
            line += f"\n<d>[Chinese] {sh.dialogue.strip()}</d>"
        prompt_bits.append(line)

    # 项目锁可能选了 Seedance，但平台只接了 H3 —— 按 H3 出，并说明为什么，
    # 免得用户拿着一个"生成不了"的节点干瞪眼
    data: dict[str, Any] = {
        "prompt": "\n".join(prompt_bits)[:7000],
        "model": "MiniMax-H3",
        "provider": "compshare",
        "resolution": seg.resolution or "480P",
        "ratio": ratio,
        "duration": max(4, min(30, round(float(seg.target_duration_s) or 5))),
        "segment_id": seg.id,
        "segment_no": seg.segment_no,
        "asset_id": seg.render_asset_id,
        "status": "succeeded" if seg.render_asset_id else "idle",
    }
    seg_model = (seg.model or "").strip()
    if seg_model and seg_model not in ("MiniMax-H3", "minimax-h3-lite"):
        data["_issues"] = [
            f"项目锁定的模型是 {seg_model}，平台当前只接入 H3，已按 H3 设置"
        ]
    return data


def _txt(v: Any) -> str:
    return str(v or "").strip()


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        k = _txt(raw)
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _shot_hits(seg: Any, name: str, scene_chars: set[str]) -> bool:
    """这一段是否"用得上"这个角色：锚定 / 台词动作提到 / 所属场有他。"""
    if name in scene_chars:
        return True
    for sh in getattr(seg, "shots", None) or []:
        if name in _txt(getattr(sh, "anchor_character", "")):
            return True
        blob = f"{getattr(sh, 'action', '') or ''}{getattr(sh, 'dialogue', '') or ''}"
        if name in blob:
            return True
    return False


def collect_settings(
    episode: ScriptEpisode, scenes: list[Any], segments: list[Any]
) -> list[dict[str, Any]]:
    """把一集里的「角色 / 场景 / 道具」汇总成待建图清单。

    角色优先用 `episode.cast_json`（写剧本时一并产出，带外貌和服装描述）；
    没有就退回场 / 节拍 / 镜头锚定里的名字 —— 只能出「名字 + 三视图」这种
    通用提示词，质量差一截，但至少画布结构是完整的，用户补一句描述就能用。

    道具只认 `props_json`：从动作文案里猜「一本书/一把刀」误报太高，不做。
    """
    scene_by_id = {str(sc.id): sc for sc in scenes}
    scene_chars = {
        str(sc.id): set(_dedupe(list(sc.characters_json or []))) for sc in scenes
    }
    items: list[dict[str, Any]] = []

    # ---- 角色 ----
    cast = [c for c in (episode.cast_json or []) if isinstance(c, dict)]
    names = _dedupe([_txt(c.get("name")) for c in cast])
    if not names:
        # 兜底：从场名单、节拍名单、镜头锚定里收集
        pool: list[str] = []
        for sc in scenes:
            pool += list(sc.characters_json or [])
            for b in sc.beats or []:
                pool += list(b.characters_json or [])
        for seg in segments:
            for sh in getattr(seg, "shots", None) or []:
                pool.append(_txt(getattr(sh, "anchor_character", "")))
        names = _dedupe(pool)
        cast = [{"name": n} for n in names]

    by_name = {_txt(c.get("name")): c for c in cast if _txt(c.get("name"))}
    for name in names:
        c = by_name.get(name, {})
        desc = _txt(c.get("desc"))
        role = _txt(c.get("role"))
        prompt = _txt(c.get("prompt"))
        if not prompt:
            head = f"{name}（{role}）" if role else name
            prompt = (
                f"{head}。{desc + '。' if desc else ''}"
                "角色三视图：正面 / 侧面 / 背面，同一角色，全身站姿，"
                "纯色浅灰背景，冷调写实，胶片颗粒，画面无文字"
            )
        hit = [
            str(seg.id)
            for seg in segments
            if _shot_hits(seg, name, scene_chars.get(str(seg.scene_id), set()))
        ]
        items.append(
            {
                "key": f"character:{name}",
                "kind": "character",
                "title": f"角色 · {name}",
                "segments": hit,
                "data": {
                    "title": f"角色 · {name}",
                    "prompt": prompt,
                    "aspect_ratio": SUBJECT_ASPECT["character"],
                    "model": "gpt-image-2.5",
                    "status": "idle",
                    "subject_kind": "character",
                    "subject_key": name,
                    "source": "episode",
                    "episode_id": episode.id,
                },
            }
        )

    # ---- 场景（按资产智能体给出的母场景归并；未拆解时退回原场头）----
    scene_items: dict[str, dict[str, Any]] = {}
    for sc in scenes:
        loc = _txt(getattr(sc, "asset_location", "")) or _txt(getattr(sc, "location", ""))
        if not loc:
            continue
        tod = _txt(getattr(sc, "time_of_day", ""))
        ie = _txt(getattr(sc, "int_ext", ""))
        goal = _txt(getattr(sc, "dramatic_goal", ""))
        hit = [str(seg.id) for seg in segments if str(seg.scene_id) == str(sc.id)]
        current = scene_items.get(loc)
        if current is not None:
            current["segments"] = _dedupe([*current["segments"], *hit])
            continue
        bits = [loc]
        if tod:
            bits.append(tod)
        if ie:
            bits.append(ie)
        prompt = _txt(getattr(sc, "asset_prompt", ""))
        description = _txt(getattr(sc, "asset_description", ""))
        if not prompt:
            prompt = (description + "。") if description else ("，".join(bits) + "。")
            if goal:
                prompt += f"{goal}。"
            prompt += "电影感场景概念图，环境空镜，不出现人物，无文字"
        scene_items[loc] = {"segments": hit, "prompt": prompt}

    for loc, scene_item in scene_items.items():
        items.append(
            {
                "key": f"scene:{loc}",
                "kind": "scene",
                "title": f"场景 · {loc}",
                "segments": scene_item["segments"],
                "data": {
                    "title": f"场景 · {loc}",
                    "prompt": scene_item["prompt"],
                    "aspect_ratio": "16:9",
                    "model": "gpt-image-2.5",
                    "status": "idle",
                    "subject_kind": "scene",
                    "subject_key": loc,
                    "source": "episode",
                    "episode_id": episode.id,
                },
            }
        )

    # ---- 道具 ----
    scene_no_to_id = {int(getattr(sc, "scene_no", 0) or 0): str(sc.id) for sc in scenes}
    for p in [x for x in (episode.props_json or []) if isinstance(x, dict)]:
        name = _txt(p.get("name"))
        if not name:
            continue
        desc = _txt(p.get("desc"))
        prompt = _txt(p.get("prompt")) or (
            f"{name}。{desc + '。' if desc else ''}"
            "物件特写，居中对齐，纯色深灰背景，产品级打光，细节清晰，无文字"
        )
        try:
            scene_no = int(p.get("scene_no") or 0)
        except (TypeError, ValueError):
            scene_no = 0
        sid = scene_no_to_id.get(scene_no)
        hit = [str(seg.id) for seg in segments if sid and str(seg.scene_id) == sid]
        items.append(
            {
                "key": f"prop:{name}",
                "kind": "prop",
                "title": f"道具 · {name}",
                "segments": hit,
                "data": {
                    "title": f"道具 · {name}",
                    "prompt": prompt,
                    "aspect_ratio": "1:1",
                    "model": "gpt-image-2.5",
                    "status": "idle",
                    "subject_kind": "prop",
                    "subject_key": name,
                    "source": "episode",
                    "episode_id": episode.id,
                },
            }
        )

    return items


def setting_block_top(total_h: float) -> float:
    """设定区整体贴到主链上方：底边留 80px，别和剧本文本节点贴住。"""
    return SEG_Y0 - 80 - total_h


def _asset_node_data(asset: Asset) -> dict[str, Any]:
    raw, thumb = asset_service.signed_urls(asset)
    return {
        "asset_id": asset.id,
        "name": asset.name,
        "anchor_code": asset.anchor_code or "",
        "media_kind": asset.kind if asset.kind in {"image", "video", "audio"} else "file",
        "role": asset.role,
        "target_kind": asset.target_kind,
        "target_id": asset.target_id,
        "url": raw,
        "thumb_url": thumb,
        "source": "project",
    }


async def _assets_for_episode(
    session: AsyncSession,
    project_id: str,
    episode: ScriptEpisode,
    segments: list[Any],
) -> list[Asset]:
    """返回设定资产和本集分镜实际引用的媒体，供资产节点同步。"""
    segment_ids = {str(seg.id) for seg in segments}
    shot_ids = {
        str(shot.id)
        for seg in segments
        for shot in (getattr(seg, "shots", None) or [])
    }
    subject_ids: set[str] = set()
    for cast in episode.cast_json or []:
        if isinstance(cast, dict) and _txt(cast.get("name")):
            subject_ids.add(
                subject_prompt_service.subject_id("character", _txt(cast.get("name")))
            )
    for scene in episode.scenes or []:
        location = _txt(getattr(scene, "asset_location", "")) or _txt(scene.location)
        if location:
            subject_ids.add(subject_prompt_service.subject_id("scene", location))
    for prop in episode.props_json or []:
        if isinstance(prop, dict) and _txt(prop.get("name")):
            subject_ids.add(
                subject_prompt_service.subject_id("prop", _txt(prop.get("name")))
            )
    rows = list(
        await session.scalars(
            select(Asset)
            .where(Asset.project_id == project_id, Asset.status == "ready")
            .order_by(Asset.created_at)
        )
    )
    return [
        asset
        for asset in rows
        if asset_service.is_confirmed_subject_asset(asset)
        and (
            str(asset.target_id or "") in subject_ids | segment_ids | shot_ids
            or asset.id in {str(seg.render_asset_id) for seg in segments if seg.render_asset_id}
        )
    ]


async def canvas_from_episode(
    session: AsyncSession,
    user: AppUser,
    project_id: str,
    episode_id: str,
    *,
    with_settings: bool = True,
    wire_settings: bool = False,
) -> tuple[Canvas, dict[str, Any]]:
    """把一集的结构化数据铺成**新**画布：剧本节点 + 每段一个视频节点。
    `with_settings` 打开时再铺角色 / 场景 / 道具的参考图并连到相关段。

    同一集已经有画布时不要用这个（会多出一张），用 sync_canvas_from_episode。
    """
    project = await project_service.get_project(session, user.id, project_id)
    ratio = str((project.locks_json or {}).get("aspect_ratio") or "9:16")
    if ratio not in cs.VIDEO_RATIOS:
        ratio = "9:16"

    episode = await session.scalar(
        select(ScriptEpisode)
        .where(ScriptEpisode.id == episode_id, ScriptEpisode.project_id == project_id)
        .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
    )
    if episode is None:
        raise NotFound("分集不存在", detail={"episode_id": episode_id})

    # 段没有 episode_id，经 scene 关联；用现成的按集查询，别在画布层再写一遍 join
    segments = await storyboard_service.list_segments_by_episode(session, episode_id)
    assets = await _assets_for_episode(session, project_id, episode, segments)

    scenes = sorted(episode.scenes, key=lambda s: s.scene_no) if episode.scenes else []
    text_node = cs.make_node(
        "text", position={"x": -420, "y": -40}, data=_episode_text_data(episode, scenes)
    )

    nodes: list[dict[str, Any]] = [text_node]
    edges: list[dict[str, Any]] = []
    seg_node: dict[str, str] = {}
    for i, seg in enumerate(segments):
        # 横排优先：竖着堆 6 段会有 2300px 高，自适应后缩放只有 0.39，字全糊。
        # 每行 3 张竖卡（300 宽 × 9:16 ≈ 546 高），两行刚好占满 1440 宽的屏
        col, row = i % SEG_COLS, i // SEG_COLS
        node = cs.make_node(
            "video",
            position={"x": 120 + col * SEG_COL_W, "y": SEG_Y0 + row * SEG_ROW_H},
            data=_segment_video_data(seg, ratio),
        )
        nodes.append(node)
        seg_node[str(seg.id)] = str(node["id"])
        edges.append(
            {
                "id": f"e_{node['id'][2:]}",
                "source": text_node["id"],
                "target": node["id"],
                "sourceHandle": "out",
                "targetHandle": "in",
                "data": {"source_type": "STRING"},
            }
        )

    # 设定区：角色 / 场景 / 道具各出一张参考图，连到用得上的那几段
    if with_settings:
        items = collect_settings(episode, scenes, segments)
        positions, total_h = layout_settings(items)
        top = setting_block_top(total_h)
        for item, pos in zip(items, positions):
            node = cs.make_node(
                "image",
                position={"x": pos["x"], "y": pos["y"] + top},
                data=item["data"],
            )
            nodes.append(node)
            # 参考线默认不画：9 个素材 × 6 段能拉出 26 条线，交叉成蛛网，
            # 整张画布就没法看了。素材靠标题和位置自解释，需要显式连线时再开。
            if not wire_settings:
                continue
            for seg_id in item["segments"]:
                target = seg_node.get(seg_id)
                if not target:
                    continue
                edges.append(
                    {
                        "id": f"e_{node['id'][2:]}_{target[2:]}",
                        "source": node["id"],
                        "target": target,
                        "sourceHandle": "out",
                        "targetHandle": "in",
                        "data": {"source_type": "IMAGE"},
                    }
                )

    # 已登记媒体单独使用 asset 节点，和“待生成的设定图”区分开。
    for i, asset in enumerate(assets):
        col, row = i % 3, i // 3
        nodes.append(
            cs.make_node(
                "asset",
                position={"x": 1320 + col * 260, "y": SEG_Y0 + row * 190},
                data=_asset_node_data(asset),
            )
        )

    doc, issues = cs.normalize_doc(
        {"nodes": nodes, "edges": edges, "viewport": {"x": 120, "y": 300, "zoom": 0.6}}
    )
    canvas = await create_canvas(
        session,
        user,
        project_id,
        name=f"第 {episode.episode_no} 集 · {episode.title}",
        doc=doc,
        origin="from_episode",
        note="from episode",
    )
    return canvas, {
        "episode_id": episode.id,
        "segments": len(segments),
        "settings": len(nodes) - len(segments) - len(assets) - 1,
        "assets": len(assets),
        "nodes": len(nodes),
        "issues": issues,
    }


SEG_COMPARE_KEYS = (
    "prompt",
    "duration",
    "ratio",
    "resolution",
    "model",
    "status",
    "segment_no",
    "asset_id",
)
TEXT_COMPARE_KEYS = ("title", "content")
SETTING_COMPARE_KEYS = ("title", "prompt", "aspect_ratio")
ASSET_COMPARE_KEYS = ("name", "anchor_code", "media_kind", "role", "target_kind", "target_id")


def _changed_keys(
    old: dict[str, Any], new: dict[str, Any], keys: tuple[str, ...]
) -> list[str]:
    """哪些业务字段变了。normalize 会往 data 里塞 _issues 之类的内部键，
    整体比一定不等，所以只挑关心的键比。"""
    old = old or {}
    return [k for k in keys if old.get(k) != new.get(k)]


def plan_episode_sync(
    canvas: Canvas,
    episode: ScriptEpisode,
    segments: list[Any],
    assets: list[Asset],
    ratio: str,
    *,
    with_settings: bool = True,
    wire_settings: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """算出「把这一集同步到这张画布」要做哪些 ops。**不写库**。

    sync 拿它去 apply_ops，stale 检查拿它看 ops 是否为空 —— 两边共用同一套判定，
    不会出现「提示说过期、点同步却什么都没变」这种自相矛盾。
    """
    doc = canvas.doc_json or {}
    nodes = doc.get("nodes") or []
    text_node = next(
        (n for n in nodes if (n.get("data") or {}).get("episode_id") == episode.id), None
    )
    by_segment: dict[str, dict[str, Any]] = {}
    for n in nodes:
        sid = (n.get("data") or {}).get("segment_id")
        if sid:
            by_segment[str(sid)] = n

    scenes = sorted(episode.scenes, key=lambda s: s.scene_no) if episode.scenes else []
    ops: list[dict[str, Any]] = []
    new_edges: list[tuple[str, str]] = []  # (新节点 id, 该连的上游 id)
    summary: dict[str, Any] = {
        "text_changed": False,
        "text_fields": [],
        "changed": [],
        "added": [],
        "removed": [],
        "settings_added": [],
        "settings_changed": [],
        "settings_removed": [],
    }

    text_id = str(text_node["id"]) if text_node else ""
    text_data = _episode_text_data(episode, scenes)
    if text_node is None:
        # 保底：画布被手工改丢了剧本节点，补一个回去
        text_id = cs._uid()
        ops.append(
            {
                "op": "add_node",
                "id": text_id,
                "kind": "text",
                "x": -420,
                "y": -40,
                "data": text_data,
            }
        )
        summary["text_changed"] = True
        summary["text_fields"] = ["节点缺失"]
    else:
        diff = _changed_keys(text_node.get("data") or {}, text_data, TEXT_COMPARE_KEYS)
        if diff:
            ops.append({"op": "update_node", "id": text_id, "data": text_data})
            summary["text_changed"] = True
            summary["text_fields"] = diff

    live: set[str] = set()
    for i, seg in enumerate(segments):
        live.add(str(seg.id))
        data = _segment_video_data(seg, ratio)
        node = by_segment.get(str(seg.id))
        if node is not None:
            diff = _changed_keys(node.get("data") or {}, data, SEG_COMPARE_KEYS)
            if diff:
                ops.append({"op": "update_node", "id": node["id"], "data": data})
                summary["changed"].append({"segment_no": seg.segment_no, "fields": diff})
            continue
        col, row = i % SEG_COLS, i // SEG_COLS
        nid = cs._uid()
        ops.append(
            {
                "op": "add_node",
                "id": nid,
                "kind": "video",
                "x": 120 + col * SEG_COL_W,
                "y": SEG_Y0 + row * SEG_ROW_H,
                "data": data,
            }
        )
        new_edges.append((nid, text_id))
        summary["added"].append(seg.segment_no)

    for sid, node in by_segment.items():
        if sid not in live:
            ops.append({"op": "delete_node", "id": node["id"]})
            summary["removed"].append((node.get("data") or {}).get("segment_no"))

    # ---- 已登记资产 ----
    # 只增补/更新，不因画布缺节点删除资产；画布是视图，删除节点不等于删除源文件。
    by_asset: dict[str, dict[str, Any]] = {}
    for n in nodes:
        if n.get("kind") != "asset":
            continue
        aid = (n.get("data") or {}).get("asset_id")
        if aid:
            by_asset[str(aid)] = n
    summary["assets_added"] = []
    summary["assets_changed"] = []
    summary["assets_removed"] = []
    live_assets = {str(asset.id) for asset in assets}
    for i, asset in enumerate(assets):
        data = _asset_node_data(asset)
        node = by_asset.get(str(asset.id))
        if node is None:
            col, row = i % 3, i // 3
            ops.append(
                {
                    "op": "add_node",
                    "id": f"asset_{asset.id}",
                    "kind": "asset",
                    "x": 1320 + col * 260,
                    "y": SEG_Y0 + row * 190,
                    "data": data,
                }
            )
            summary["assets_added"].append(asset.name or asset.id)
            continue
        diff = _changed_keys(node.get("data") or {}, data, ASSET_COMPARE_KEYS)
        if diff:
            ops.append({"op": "update_node", "id": node["id"], "data": data})
            summary["assets_changed"].append(
                {"name": asset.name or asset.id, "fields": diff}
            )
    for asset_id, node in by_asset.items():
        data = node.get("data") or {}
        if asset_id not in live_assets and data.get("source") == "project":
            ops.append({"op": "delete_node", "id": node["id"]})
            summary["assets_removed"].append(str(data.get("name") or asset_id))

    # ---- 设定区（角色 / 场景 / 道具）----
    # 画布上早先没有设定节点的（老画布），第一次 sync 会补齐；
    # 用户不想要可以把 with_settings 关掉。
    if with_settings:
        settings = collect_settings(episode, scenes, segments)
        by_subject: dict[str, dict[str, Any]] = {}
        for n in nodes:
            d = n.get("data") or {}
            sk, kind = d.get("subject_key"), d.get("subject_kind")
            if sk and kind:
                by_subject[f"{kind}:{sk}"] = n
        seg_node_id = {sid: str(n["id"]) for sid, n in by_segment.items()}
        new_setting_ids: set[str] = set()
        existing_edges = {
            (e.get("source"), e.get("target")) for e in (doc.get("edges") or [])
        }
        positions, total_h = layout_settings(settings)
        top = setting_block_top(total_h)

        for i, item in enumerate(settings):
            node = by_subject.get(item["key"])
            if node is None:
                nid = cs._uid()
                pos = positions[i]
                ops.append(
                    {
                        "op": "add_node",
                        "id": nid,
                        "kind": "image",
                        "x": pos["x"],
                        "y": pos["y"] + top,
                        "data": item["data"],
                    }
                )
                summary["settings_added"].append(item["title"])
            else:
                nid = str(node["id"])
                diff = _changed_keys(
                    node.get("data") or {}, item["data"], SETTING_COMPARE_KEYS
                )
                if diff:
                    ops.append({"op": "update_node", "id": nid, "data": item["data"]})
                    summary["settings_changed"].append(
                        {"title": item["title"], "fields": diff}
                    )
            # 参考图 → 用得上的那几段（默认不画线，理由见 canvas_from_episode）
            new_setting_ids.add(nid)
            if wire_settings:
                for seg_id in item["segments"]:
                    target = seg_node_id.get(seg_id)
                    if target and (nid, target) not in existing_edges:
                        ops.append({"op": "connect", "source": nid, "target": target})

        if not wire_settings:
            # 关掉参考线时，把早先版本画上去的「素材 → 段」连线一并清掉，
            # 否则用户从旧的蛛网画布同步过来会一直看着那堆线
            all_settings = {str(n["id"]) for n in by_subject.values()} | new_setting_ids
            seg_ids = set(seg_node_id.values())
            for e in doc.get("edges") or []:
                if str(e.get("source")) in all_settings and str(e.get("target")) in seg_ids:
                    ops.append({"op": "disconnect", "edge_id": e.get("id")})

        live_subjects = {it["key"] for it in settings}
        for key, node in by_subject.items():
            if key not in live_subjects:
                ops.append({"op": "delete_node", "id": node["id"]})
                summary["settings_removed"].append(
                    str((node.get("data") or {}).get("title") or key)
                )

    # 连线放在增删之后：先保证节点都在，再连
    for nid, upstream in new_edges:
        if upstream:
            ops.append({"op": "connect", "source": upstream, "target": nid})

    return ops, summary, text_id


async def _find_episode_canvas(
    session: AsyncSession, project_id: str, episode_id: str
) -> Canvas | None:
    """靠剧本节点上的 episode_id 找回这一集的画布（新的优先）。"""
    rows = list(
        await session.scalars(
            select(Canvas)
            .where(Canvas.project_id == project_id)
            .order_by(Canvas.created_at.desc())
        )
    )
    for c in rows:
        for n in (c.doc_json or {}).get("nodes") or []:
            if (n.get("data") or {}).get("episode_id") == episode_id:
                return c
    return None


def _prepare_canvas_binding(
    canvas: Canvas,
    episode: ScriptEpisode,
    segments: list[Any],
    settings: list[dict[str, Any]],
) -> tuple[Canvas, dict[str, int]]:
    """给未绑定画布的模板占位节点临时加绑定键，让同步计划能原位复用它们。

    这里只改深拷贝，不直接碰 ORM 对象。真正写库仍由 plan + apply_ops 完成，
    因此占位节点会进入版本历史，冲突处理也和普通画布保存一致。
    """
    working = copy.copy(canvas)
    doc = copy.deepcopy(canvas.doc_json or cs.blank_doc())
    nodes = doc.get("nodes") or []
    reused = {"text": 0, "video": 0, "image": 0}

    text_placeholders = []
    video_placeholders = []
    image_placeholders = []
    for node in nodes:
        data = node.get("data") or {}
        kind = node.get("kind")
        if kind == "text" and not data.get("episode_id"):
            content = str(data.get("content") or "")
            title = str(data.get("title") or "")
            if (
                not content.strip()
                or "把这一集的分场与节拍贴到这里" in content
                or re.match(r"^第\s*\d+\s*集\s*[·｜|]\s*剧本$", title)
            ):
                text_placeholders.append(node)
        elif kind == "video" and not data.get("segment_id"):
            if not str(data.get("prompt") or "").strip() and not data.get("asset_id"):
                video_placeholders.append(node)
        elif kind == "image" and not data.get("subject_kind"):
            if (
                not str(data.get("prompt") or "").strip()
                and not data.get("asset_id")
                and not data.get("url")
            ):
                image_placeholders.append(node)

    if text_placeholders:
        text_placeholders[0].setdefault("data", {})["episode_id"] = episode.id
        reused["text"] = 1
    for node, segment in zip(video_placeholders, segments):
        node.setdefault("data", {})["segment_id"] = segment.id
        reused["video"] += 1
    for node, item in zip(image_placeholders, settings):
        data = node.setdefault("data", {})
        data["subject_kind"] = item["kind"]
        data["subject_key"] = item["data"]["subject_key"]
        reused["image"] += 1

    working.doc_json = doc
    return working, reused


async def bind_canvas_to_episode(
    session: AsyncSession,
    user: AppUser,
    canvas_id: str,
    episode_id: str,
    *,
    with_settings: bool = True,
) -> tuple[Canvas, dict[str, Any]]:
    """把已有未绑定画布绑定到一集，并在原画布内同步，不另建画布。"""
    canvas = await get_owned(session, user, canvas_id)
    for node in (canvas.doc_json or {}).get("nodes") or []:
        bound = str((node.get("data") or {}).get("episode_id") or "")
        if bound:
            if bound != episode_id:
                raise ValidationError("这张画布已经绑定其他剧集，不能直接改绑")
            synced, report, _ = await sync_canvas_from_episode(
                session, user, canvas.project_id, episode_id, with_settings=with_settings
            )
            return synced, report

    project = await project_service.get_project(session, user.id, canvas.project_id)
    ratio = str((project.locks_json or {}).get("aspect_ratio") or "9:16")
    if ratio not in cs.VIDEO_RATIOS:
        ratio = "9:16"
    episode = await session.scalar(
        select(ScriptEpisode)
        .where(
            ScriptEpisode.id == episode_id,
            ScriptEpisode.project_id == canvas.project_id,
        )
        .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
    )
    if episode is None:
        raise NotFound("分集不存在", detail={"episode_id": episode_id})
    segments = await storyboard_service.list_segments_by_episode(session, episode_id)
    assets = await _assets_for_episode(session, canvas.project_id, episode, segments)
    scenes = sorted(episode.scenes, key=lambda scene: scene.scene_no)
    settings = collect_settings(episode, scenes, segments) if with_settings else []
    working, reused = _prepare_canvas_binding(canvas, episode, segments, settings)
    ops, summary, _ = plan_episode_sync(
        working,
        episode,
        segments,
        assets,
        ratio,
        with_settings=with_settings,
    )
    synced, report = await apply_ops(
        session, user, canvas.id, ops, note=f"bind episode {episode.episode_no}"
    )
    synced.origin = "from_episode"
    await session.commit()
    report.update(
        {
            "bound": True,
            "episode_id": episode.id,
            "segments": len(segments),
            "assets": len(assets),
            "reused_placeholders": reused,
            "summary": summary,
        }
    )
    return synced, report


def _project_episode_nodes(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """只把带 episode_id 的文本卡视为剧集节点。

    设定图为了追踪来源也可能携带 episode_id，不能据此冒充剧集。
    """
    return [
        node
        for node in nodes
        if node.get("kind") == "text" and (node.get("data") or {}).get("episode_id")
    ]


async def sync_canvas_from_project(
    session: AsyncSession,
    user: AppUser,
    canvas_id: str,
) -> tuple[Canvas, dict[str, Any]]:
    """把项目全部剧集、设定、资产和分镜同步为一张可追踪关系图。"""
    canvas = await get_owned(session, user, canvas_id)
    project = await project_service.get_project(session, user.id, canvas.project_id)
    ratio = str((project.locks_json or {}).get("aspect_ratio") or "9:16")
    if ratio not in cs.VIDEO_RATIOS:
        ratio = "9:16"
    episodes = list(
        await session.scalars(
            select(ScriptEpisode)
            .where(ScriptEpisode.project_id == canvas.project_id)
            .order_by(ScriptEpisode.episode_no)
            .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
        )
    )
    if not episodes:
        raise ValidationError("项目还没有剧集，无法同步到画布")

    segments_by_episode: dict[str, list[Any]] = {}
    setting_map: dict[str, dict[str, Any]] = {}
    episode_setting_keys: dict[str, list[str]] = {}
    all_segments: list[Any] = []
    for episode in episodes:
        segments = await storyboard_service.list_segments_by_episode(session, episode.id)
        segments_by_episode[episode.id] = segments
        all_segments.extend(segments)
        keys: list[str] = []
        for item in collect_settings(episode, list(episode.scenes or []), segments):
            keys.append(item["key"])
            current = setting_map.get(item["key"])
            if current is None:
                current = copy.deepcopy(item)
                current["episodes"] = [episode.id]
                setting_map[item["key"]] = current
            else:
                current["segments"] = _dedupe(current["segments"] + item["segments"])
                current["episodes"].append(episode.id)
        episode_setting_keys[episode.id] = keys

    assets = [
        asset
        for asset in list(
            await session.scalars(
                select(Asset)
                .where(Asset.project_id == canvas.project_id, Asset.status == "ready")
                .order_by(Asset.created_at)
            )
        )
        if asset_service.is_confirmed_subject_asset(asset)
    ]
    nodes = (canvas.doc_json or {}).get("nodes") or []
    edges = (canvas.doc_json or {}).get("edges") or []
    by_episode = {
        str((n.get("data") or {}).get("episode_id")): n
        for n in _project_episode_nodes(nodes)
    }
    by_segment = {
        str((n.get("data") or {}).get("segment_id")): n
        for n in nodes
        if (n.get("data") or {}).get("segment_id")
    }
    by_setting = {
        f"{(n.get('data') or {}).get('subject_kind')}:{(n.get('data') or {}).get('subject_key')}": n
        for n in nodes
        if (n.get("data") or {}).get("subject_kind") and (n.get("data") or {}).get("subject_key")
    }
    by_asset = {
        str((n.get("data") or {}).get("asset_id")): n
        for n in nodes
        if n.get("kind") == "asset" and (n.get("data") or {}).get("asset_id")
    }
    ops: list[dict[str, Any]] = []
    node_ids: dict[str, str] = {}

    def upsert_node(
        key: str,
        existing: dict[str, Any] | None,
        kind: str,
        data: dict[str, Any],
        position: dict[str, float],
    ) -> str:
        if existing is None:
            nid = cs._uid()
            ops.append({"op": "add_node", "id": nid, "kind": kind, "position": position, "data": data})
        else:
            nid = str(existing["id"])
            ops.append({"op": "update_node", "id": nid, "position": position, "data": data})
        node_ids[key] = nid
        return nid

    for index, episode in enumerate(episodes):
        col, row = index % 4, index // 4
        upsert_node(
            f"episode:{episode.id}",
            by_episode.get(episode.id),
            "text",
            {**_episode_text_data(episode, list(episode.scenes or [])), "project_sync": True},
            {"x": -1700 + col * 370, "y": row * 430},
        )
    settings = list(setting_map.values())
    for index, item in enumerate(settings):
        col, row = index % 4, index // 4
        upsert_node(
            f"setting:{item['key']}",
            by_setting.get(item["key"]),
            "image",
            {
                **item["data"],
                # 设定节点可能源自某一集，但它不是剧集节点。显式清掉旧数据中
                # 遗留的 episode_id，避免同步器把图片误认成剧本文本。
                "episode_id": None,
                "project_sync": True,
                "episode_ids": item["episodes"],
            },
            {"x": 0 + col * 260, "y": row * 430},
        )
    for ep_index, episode in enumerate(episodes):
        for local_index, segment in enumerate(segments_by_episode[episode.id]):
            upsert_node(
                f"segment:{segment.id}",
                by_segment.get(str(segment.id)),
                "video",
                {**_segment_video_data(segment, ratio), "episode_id": episode.id, "project_sync": True},
                {"x": 1200 + local_index * 360, "y": ep_index * 430},
            )
    for index, asset in enumerate(assets):
        col, row = index % 4, index // 4
        upsert_node(
            f"asset:{asset.id}",
            by_asset.get(str(asset.id)),
            "asset",
            {**_asset_node_data(asset), "project_sync": True},
            {"x": 2100 + col * 250, "y": row * 300},
        )

    desired_managed = set(node_ids.values())
    for node in nodes:
        data = node.get("data") or {}
        managed = bool(
            (node.get("kind") == "text" and data.get("episode_id"))
            or data.get("segment_id")
            or (data.get("subject_kind") and data.get("source") == "episode")
            or (node.get("kind") == "asset" and data.get("source") == "project")
        )
        if managed and str(node.get("id")) not in desired_managed:
            ops.append({"op": "delete_node", "id": node["id"]})

    desired_edges: set[tuple[str, str]] = set()
    for previous, current in zip(episodes, episodes[1:]):
        desired_edges.add((node_ids[f"episode:{previous.id}"], node_ids[f"episode:{current.id}"]))
    for episode in episodes:
        episode_node = node_ids[f"episode:{episode.id}"]
        segment_nodes = [node_ids[f"segment:{s.id}"] for s in segments_by_episode[episode.id]]
        if segment_nodes:
            for segment_node in segment_nodes:
                desired_edges.add((episode_node, segment_node))
        else:
            for key in episode_setting_keys[episode.id]:
                desired_edges.add((episode_node, node_ids[f"setting:{key}"]))
    for item in settings:
        setting_node = node_ids[f"setting:{item['key']}"]
        for segment_id in item["segments"]:
            if f"segment:{segment_id}" in node_ids:
                desired_edges.add((setting_node, node_ids[f"segment:{segment_id}"]))
        subject_key = str(item["data"]["subject_key"])
        subject_id = subject_prompt_service.subject_id(item["kind"], subject_key)
        for asset in assets:
            # 设定图节点只接受图片引用。人物音色视频等资产仍会保留为
            # 独立资产卡，不能强连到图片输入口，否则画布类型门禁会拒绝。
            if asset.kind == "image" and str(asset.target_id or "") == subject_id:
                desired_edges.add((node_ids[f"asset:{asset.id}"], setting_node))
    for asset in assets:
        target = str(asset.target_id or "")
        if f"segment:{target}" in node_ids:
            desired_edges.add((node_ids[f"asset:{asset.id}"], node_ids[f"segment:{target}"]))
        else:
            for segment in all_segments:
                if any(str(shot.id) == target for shot in segment.shots or []):
                    desired_edges.add((node_ids[f"asset:{asset.id}"], node_ids[f"segment:{segment.id}"]))

    managed_ids = desired_managed | {
        str(n.get("id"))
        for n in nodes
        if (n.get("data") or {}).get("project_sync")
    }
    existing_edge_pairs = {(str(e.get("source")), str(e.get("target"))): e for e in edges}
    for pair, edge in existing_edge_pairs.items():
        if pair[0] in managed_ids and pair[1] in managed_ids and pair not in desired_edges:
            ops.append({"op": "disconnect", "edge_id": edge.get("id")})
    for source, target in desired_edges:
        if (source, target) not in existing_edge_pairs:
            ops.append({"op": "connect", "source": source, "target": target})

    synced, report = await apply_ops(session, user, canvas.id, ops, note="sync project graph")
    synced.origin = "from_project"
    await session.commit()
    report.update(
        {
            "scope": "project",
            "episodes": len(episodes),
            "segments": len(all_segments),
            "settings": len(settings),
            "assets": len(assets),
            "relations": len(desired_edges),
        }
    )
    return synced, report


async def sync_canvas_from_episode(
    session: AsyncSession,
    user: AppUser,
    project_id: str,
    episode_id: str,
    *,
    with_settings: bool = True,
    wire_settings: bool = False,
) -> tuple[Canvas, dict[str, Any], bool]:
    """把一集同步到画布：已有就原地更新，没有才新建。返回 (canvas, report, created)。

    这是「改分镜 → 画布跟着变」的实现。三条原则：
    - 已有节点**保持原位**（用户手工挪过就尊重他），只更新 data
    - 新出现的段补一个节点，按网格找位，并连到剧本节点
    - 库里已经删掉的段，对应节点一并删掉（连带它的连线）
    """
    existing = await _find_episode_canvas(session, project_id, episode_id)
    if existing is None:
        canvas, report = await canvas_from_episode(
            session,
            user,
            project_id,
            episode_id,
            with_settings=with_settings,
            wire_settings=wire_settings,
        )
        return canvas, report, True

    project = await project_service.get_project(session, user.id, project_id)
    ratio = str((project.locks_json or {}).get("aspect_ratio") or "9:16")
    if ratio not in cs.VIDEO_RATIOS:
        ratio = "9:16"

    episode = await session.scalar(
        select(ScriptEpisode)
        .where(ScriptEpisode.id == episode_id, ScriptEpisode.project_id == project_id)
        .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
    )
    if episode is None:
        raise NotFound("分集不存在", detail={"episode_id": episode_id})
    segments = await storyboard_service.list_segments_by_episode(session, episode_id)
    assets = await _assets_for_episode(session, project_id, episode, segments)

    ops, summary, _text_id = plan_episode_sync(
        existing,
        episode,
        segments,
        assets,
        ratio,
        with_settings=with_settings,
        wire_settings=wire_settings,
    )

    if not ops:
        # 什么都没变就别开新版本 —— 否则反复 produce 会让历史面板全是空快照
        return existing, {
            "noop": True,
            "episode_id": episode_id,
            "segments": len(segments),
            "assets": len(assets),
            "summary": summary,
            "added": [],
            "updated": [],
            "deleted": [],
            "edges_added": 0,
            "edges_removed": 0,
            "issues": [],
        }, False

    canvas, report = await apply_ops(
        session, user, existing.id, ops, note="sync from episode"
    )
    report["episode_id"] = episode_id
    report["segments"] = len(segments)
    report["assets"] = len(assets)
    report["created_segments"] = len(summary["added"])
    report["summary"] = summary
    return canvas, report, False


async def preview_episode_sync(
    session: AsyncSession,
    user: AppUser,
    canvas_id: str,
    *,
    with_settings: bool = True,
) -> dict[str, Any]:
    """这张画布相对它所属的那一集有没有过期。**不写库。**

    给前端「画布已过期 · 点此同步」用：stale=true 时把 summary 一起带回去，
    用户能看清是哪几段变了，而不是盲点一下不知道会发生什么。
    """
    canvas = await get_owned(session, user, canvas_id)
    if canvas.origin == "from_project":
        # 项目图包含多集和全局设定，不能拿单集规划器比较；否则其余剧集与
        # 全局素材都会被误报成“待删除”。项目图仍可随时手动拉取刷新。
        return {
            "stale": False,
            "applicable": True,
            "scope": "project",
            "reason": "项目级画布请用项目同步检查全部剧集",
        }
    doc = canvas.doc_json or {}
    episode_nodes = _project_episode_nodes(doc.get("nodes") or [])
    episode_id = str((episode_nodes[0].get("data") or {}).get("episode_id") or "") if episode_nodes else ""
    if not episode_id:
        return {
            "stale": False,
            "applicable": False,
            "reason": "这张画布不是从剧集铺出来的，没有可同步的源",
        }

    episode = await session.scalar(
        select(ScriptEpisode)
        .where(
            ScriptEpisode.id == episode_id,
            ScriptEpisode.project_id == canvas.project_id,
        )
        .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
    )
    if episode is None:
        return {
            "stale": False,
            "applicable": False,
            "episode_id": episode_id,
            "reason": "分集已被删除",
        }

    project = await project_service.get_project(session, user.id, canvas.project_id)
    ratio = str((project.locks_json or {}).get("aspect_ratio") or "9:16")
    if ratio not in cs.VIDEO_RATIOS:
        ratio = "9:16"

    segments = await storyboard_service.list_segments_by_episode(session, episode_id)
    assets = await _assets_for_episode(session, canvas.project_id, episode, segments)
    ops, summary, _ = plan_episode_sync(
        canvas, episode, segments, assets, ratio, with_settings=with_settings
    )

    return {
        "stale": bool(ops),
        "applicable": True,
        "episode_id": episode_id,
        "episode_title": f"第 {episode.episode_no} 集 · {episode.title}",
        "canvas_revision": canvas.head_revision,
        "segments": len(segments),
        "assets": len(assets),
        "summary": summary,
    }


_LEGACY_SCENE = re.compile(r"^##\s*第\s*(\d+)\s*场\s*·\s*(.*?)\s*·\s*(.*?)\s*$")
_LEGACY_BEAT = re.compile(
    r"^-\s*节拍\s*(\d+)\s*[（(](action|dialogue|emotion)[）)]\s*(.*?)\s*[：:]\s*(.*)$"
)
_SHOT_DIALOGUE = re.compile(r"^<d>\s*(?:\[Chinese\]\s*)?(.*?)\s*</d>$", re.I)


def _legacy_episode_payload(episode: ScriptEpisode, content: str) -> dict[str, Any] | None:
    """兼容旧画布的“节拍摘要”格式，避免升级后第一次回写污染正文。"""
    existing = {int(sc.scene_no): sc for sc in episode.scenes}
    scenes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw in content.splitlines():
        line = raw.strip()
        sm = _LEGACY_SCENE.match(line)
        if sm:
            no = int(sm.group(1))
            old = existing.get(no)
            current = {
                "scene_no": no,
                "location": sm.group(2).strip(" —-"),
                "time_of_day": sm.group(3).strip(" —-"),
                "int_ext": getattr(old, "int_ext", "内景") or "内景",
                "dramatic_goal": getattr(old, "dramatic_goal", "") or "",
                "power_geometry": getattr(old, "power_geometry", "") or "",
                "asset_location": getattr(old, "asset_location", "") or "",
                "asset_zone": getattr(old, "asset_zone", "") or "",
                "asset_description": getattr(old, "asset_description", "") or "",
                "asset_prompt": getattr(old, "asset_prompt", "") or "",
                "characters": list(getattr(old, "characters_json", None) or []),
                "beats": [],
            }
            scenes.append(current)
            continue
        bm = _LEGACY_BEAT.match(line)
        if bm and current is not None:
            kind = bm.group(2)
            who = [x.strip() for x in re.split(r"[、,/／]", bm.group(3)) if x.strip()]
            body = bm.group(4).strip()
            current["beats"].append(
                {
                    "beat_no": len(current["beats"]) + 1,
                    "kind": kind,
                    "characters": who,
                    "dialogue": body if kind == "dialogue" else "",
                    "action": body if kind != "dialogue" else "",
                }
            )
    if not scenes:
        return None
    return {"scenes": scenes}


def _episode_payload_from_canvas(
    episode: ScriptEpisode, data: dict[str, Any]
) -> dict[str, Any]:
    content = str(data.get("content") or "").strip()
    if not content:
        raise ValidationError("剧本节点正文为空，不能回写项目")

    legacy = _legacy_episode_payload(episode, content)
    if legacy is not None:
        parsed_scenes = legacy["scenes"]
        parsed_title = episode.title
        parsed_logline = episode.logline
    else:
        full = script_parser.parse_script_full(content)
        if not full.episodes or not full.episodes[0].parsed.scenes:
            raise ValidationError(
                "剧本节点没有解析出场次",
                hint="场头请写成「## 第1场：内景·地点·日」，台词写成「人物：台词」",
            )
        draft = full.episodes[0]
        parsed_scenes = [dict(sc) for sc in draft.parsed.scenes]
        parsed_title = draft.title or episode.title
        parsed_logline = draft.logline or episode.logline

    old_scenes = {int(sc.scene_no): sc for sc in episode.scenes}
    for scene in parsed_scenes:
        old = old_scenes.get(int(scene.get("scene_no") or 0))
        beats = []
        dramatic_goal = str(scene.get("dramatic_goal") or "")
        for beat in scene.get("beats") or []:
            action = str(beat.get("action") or "")
            if action.startswith("戏剧目标："):
                dramatic_goal = action.split("：", 1)[1].strip()
                continue
            speakers = [str(x) for x in (beat.get("characters") or [])]
            if speakers == ["戏剧目标"]:
                dramatic_goal = str(beat.get("dialogue") or "").strip()
                continue
            beats.append(beat)
        for index, beat in enumerate(beats, 1):
            beat["beat_no"] = index
        scene["beats"] = beats
        scene["dramatic_goal"] = dramatic_goal or getattr(old, "dramatic_goal", "")
        scene["power_geometry"] = str(scene.get("power_geometry") or getattr(old, "power_geometry", ""))
        scene["asset_location"] = str(scene.get("asset_location") or getattr(old, "asset_location", ""))
        scene["asset_zone"] = str(scene.get("asset_zone") or getattr(old, "asset_zone", ""))
        scene["asset_description"] = str(
            scene.get("asset_description") or getattr(old, "asset_description", "")
        )
        scene["asset_prompt"] = str(scene.get("asset_prompt") or getattr(old, "asset_prompt", ""))
        scene["status"] = str(scene.get("status") or getattr(old, "status", "draft"))
        scene["characters"] = list(
            dict.fromkeys(
                str(name)
                for beat in beats
                for name in (beat.get("characters") or [])
                if str(name).strip()
            )
        )

    parsed_title = re.sub(r"^第\s*\d+\s*集\s*[·｜|]?\s*", "", parsed_title).strip()
    node_title = re.sub(
        r"^第\s*\d+\s*集\s*[·｜|]?\s*", "", str(data.get("title") or "")
    ).strip()
    # 标题输入框和正文集头都能编辑：优先采用相对项目原值真正发生变化的一边。
    title = node_title if node_title and node_title != episode.title else parsed_title
    return {
        "episode_no": episode.episode_no,
        "title": title or episode.title,
        "logline": parsed_logline,
        "target_duration_s": episode.target_duration_s,
        "status": episode.status,
        "cast": list(episode.cast_json or []),
        "props": list(episode.props_json or []),
        "scenes": parsed_scenes,
    }


def _shots_from_canvas_prompt(prompt: str) -> list[dict[str, str]] | None:
    """解析平台自己生成的逐镜提示词；自由格式 H3 长提示词不会被猜写回。"""
    shots: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in (prompt or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        dm = _SHOT_DIALOGUE.match(line)
        if dm and current is not None:
            current["dialogue"] = dm.group(1).strip()
            continue
        head, sep, action = line.partition("：")
        if not sep:
            head, sep, action = line.partition(":")
        parts = [x.strip() for x in head.split("·") if x.strip()]
        if len(parts) < 3:
            return None
        shot_size, camera_view, camera_move = parts[:3]
        if (
            shot_size not in camera_rules.SHOT_SIZE
            or camera_view not in camera_rules.CAMERA_VIEW
            or camera_move not in camera_rules.CAMERA_MOVE
        ):
            return None
        current = {
            "shot_size": shot_size,
            "camera_view": camera_view,
            "camera_move": camera_move,
            "action": action.strip(),
            "dialogue": "",
        }
        if "空镜" in parts[3:]:
            current["action"] = f"空镜：{current['action']}"
        shots.append(current)
    return shots or None


async def sync_project_from_canvas(
    session: AsyncSession,
    user: AppUser,
    canvas_id: str,
) -> tuple[Canvas, dict[str, Any]]:
    """把画布中已绑定的剧集、素材和分镜修改回写项目，再规范化回画布。"""
    canvas = await get_owned(session, user, canvas_id)
    nodes = (canvas.doc_json or {}).get("nodes") or []
    text_nodes = _project_episode_nodes(nodes)
    if not text_nodes:
        raise ValidationError(
            "这张画布没有绑定剧集，不能回写项目",
            hint="先用「按分集铺开」创建剧集画布",
        )

    report: dict[str, Any] = {
        "direction": "to_project",
        "episode": False,
        "episodes": [],
        "settings": [],
        "storyboards": [],
        "assets": [],
        "warnings": [],
    }

    episodes: dict[str, ScriptEpisode] = {}
    for text_node in text_nodes:
        episode_id = str((text_node.get("data") or {}).get("episode_id") or "")
        episode = await script_service.get_episode_detail(
            session, canvas.project_id, episode_id
        )
        payload = _episode_payload_from_canvas(episode, text_node.get("data") or {})
        episode = await script_service.upsert_episode(
            session, user.id, canvas.project_id, payload
        )
        episodes[episode.id] = episode
        report["episodes"].append(episode.episode_no)
    report["episode"] = True

    # 素材提示节点 → 人物/场景/道具设定。
    setting_state: dict[str, dict[str, Any]] = {}
    for episode_id, episode in episodes.items():
        cast = [dict(x) for x in (episode.cast_json or []) if isinstance(x, dict)]
        props = [dict(x) for x in (episode.props_json or []) if isinstance(x, dict)]
        scenes_by_location: dict[str, list[ScriptScene]] = {}
        for scene in episode.scenes:
            scene_key = str(scene.asset_location or scene.location or "").strip()
            if scene_key:
                scenes_by_location.setdefault(scene_key, []).append(scene)
        setting_state[episode_id] = {
            "episode": episode,
            "cast": {str(x.get("name") or ""): x for x in cast},
            "props": {str(x.get("name") or ""): x for x in props},
            "scenes": scenes_by_location,
        }
    for node in nodes:
        data = node.get("data") or {}
        subject_kind = str(data.get("subject_kind") or "")
        subject_key = str(data.get("subject_key") or "").strip()
        prompt = str(data.get("prompt") or "").strip()
        if not subject_kind or not subject_key:
            continue
        matched = False
        for state in setting_state.values():
            if subject_kind == "character" and subject_key in state["cast"]:
                state["cast"][subject_key]["prompt"] = prompt
                matched = True
            elif subject_kind == "prop" and subject_key in state["props"]:
                state["props"][subject_key]["prompt"] = prompt
                matched = True
            elif subject_kind == "scene" and subject_key in state["scenes"]:
                # 同一地点跨集共用空间合同，避免各集重新拉取时提示词分叉。
                for scene in state["scenes"][subject_key]:
                    scene.asset_prompt = prompt
                matched = True
        if not matched:
            report["warnings"].append(f"素材节点「{subject_key}」没有匹配到项目设定")
            continue
        report["settings"].append(subject_key)
    for state in setting_state.values():
        state["episode"].cast_json = list(state["cast"].values())
        state["episode"].props_json = list(state["props"].values())

    # 分镜节点 → 段参数与逐镜动作。自由格式 prompt 只保留在画布，不做不可靠反解。
    by_segment: dict[str, Any] = {}
    for episode_id in episodes:
        for segment in await storyboard_service.list_segments_by_episode(session, episode_id):
            by_segment[str(segment.id)] = segment
    for node in nodes:
        data = node.get("data") or {}
        segment_id = str(data.get("segment_id") or "")
        if not segment_id:
            continue
        segment = by_segment.get(segment_id)
        if segment is None:
            report["warnings"].append(f"分镜节点 {node.get('id')} 对应的段已不存在")
            continue
        duration = int(data.get("duration") or segment.target_duration_s or 0)
        if duration not in storyboard_service.H3_DURATIONS:
            raise ValidationError(
                f"分镜段 {segment.segment_no} 时长 {duration}s 不是 H3 合法档位",
                hint="请选择 4~15 秒",
            )
        segment.target_duration_s = duration
        resolution = str(data.get("resolution") or segment.resolution or "480P")
        ratio = str(data.get("ratio") or segment.ratio or "9:16")
        if resolution not in cs.VIDEO_RESOLUTIONS:
            raise ValidationError(
                f"分镜段 {segment.segment_no} 分辨率 {resolution} 不受支持",
                detail={"valid": cs.VIDEO_RESOLUTIONS},
            )
        if ratio not in cs.VIDEO_RATIOS:
            raise ValidationError(
                f"分镜段 {segment.segment_no} 画幅 {ratio} 不受支持",
                detail={"valid": cs.VIDEO_RATIOS},
            )
        segment.resolution = resolution
        segment.ratio = ratio
        # 当前生产链以 H3 为主，画布里遗留的展示名称不能污染分镜模型锁。
        requested_model = str(data.get("model") or segment.model or "MiniMax-H3")
        segment.model = (
            requested_model
            if requested_model in {"MiniMax-H3", "minimax-h3", "minimax-h3-lite"}
            else "MiniMax-H3"
        )
        segment.node_ref = str(node.get("id") or "")[:64] or None
        asset_id = str(data.get("asset_id") or "")
        if asset_id:
            asset = await asset_service.get_owned_asset(session, user, asset_id)
            if asset.project_id != canvas.project_id or asset.kind != "video":
                raise ValidationError(f"分镜段 {segment.segment_no} 绑定的不是本项目视频资产")
            segment.render_asset_id = asset.id
        parsed_shots = _shots_from_canvas_prompt(str(data.get("prompt") or ""))
        if parsed_shots is not None and len(parsed_shots) == len(segment.shots):
            for shot, parsed in zip(sorted(segment.shots, key=lambda x: x.shot_no), parsed_shots):
                shot.shot_size = parsed["shot_size"]
                shot.camera_view = parsed["camera_view"]
                shot.camera_move = parsed["camera_move"]
                shot.action = parsed["action"]
                shot.dialogue = parsed["dialogue"]
        elif str(data.get("prompt") or "").strip() != _segment_video_data(segment, segment.ratio).get("prompt"):
            report["warnings"].append(
                f"分镜段 {segment.segment_no} 使用自由格式提示词，已回写参数，未反解逐镜字段"
            )
        segment.qc_status = "stale"
        report["storyboards"].append(segment.segment_no)

    # 实体资产节点只允许改名称和锚点；删除画布节点不会删除源文件。
    for node in nodes:
        if node.get("kind") != "asset":
            continue
        data = node.get("data") or {}
        asset_id = str(data.get("asset_id") or "")
        if not asset_id:
            continue
        asset = await asset_service.get_owned_asset(session, user, asset_id)
        if asset.project_id != canvas.project_id:
            continue
        asset.name = str(data.get("name") or asset.name)[:255]
        asset.anchor_code = str(data.get("anchor_code") or "")[:24] or None
        report["assets"].append(asset.id)

    await session.commit()

    # 回写完成后以项目数据重新规范化节点，避免两边显示继续分叉。
    if canvas.origin == "from_project" or len(text_nodes) > 1:
        synced, pull_report = await sync_canvas_from_project(session, user, canvas.id)
    else:
        only_episode_id = str((text_nodes[0].get("data") or {}).get("episode_id") or "")
        synced, pull_report, _created = await sync_canvas_from_episode(
            session, user, canvas.project_id, only_episode_id
        )
    report["normalized"] = pull_report
    return synced, report


async def parse_upload(raw_bytes: bytes) -> dict[str, Any]:
    try:
        return json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError(
            "不是合法的 JSON 文件", detail={"error": str(exc)[:200]}
        ) from exc


# ---------------- 批量运维（智能体 / 批量脚本共用） ----------------

# ---------------- 节点尺寸与画幅预设 ----------------
# 与前端 frontend/src/features/canvas/nodePresets.ts **同一口径**：服务端没有 measured，
# 只能用公式估；估矮了就会把两行叠在一起（旧版按 372×560 估 9:16 的视频卡，实际 661 高）。
NODE_W: dict[str, int] = {
    "text": 320,
    "image": 320,
    "video": 300,
    "asset": 220,
    "compose": 240,
    "agent": 260,
}
REF_W = 220  # 设定参考图（角色/场景/道具）用窄卡，别抢主视觉
CARD_CHROME_H = 48  # 标题行 20 + 卡片上下 padding 20 + 媒体 mb-2 8
CARD_PAD_X = 20  # p-2.5，媒体区可用宽 = 卡宽 - 20
MEDIA_MAX_H = 560  # 脏数据兜底，防止 1:99 之类把一张卡拉到无限高
DEFAULT_ASPECT = {"image": "9:16", "video": "9:16", "compose": "16:9"}
# 设定图预设：角色立绘竖版、场景横构图、道具方图
SUBJECT_ASPECT = {"character": "16:9", "scene": "16:9", "prop": "1:1", "shot": "9:16"}
COL_GAP = 80
ROW_GAP = 120
# 一集铺画布时的排布：每行 3 张竖卡（300 宽 × 9:16 ≈ 546 高），列距 380 / 行距 636
SEG_COLS = 3
SEG_COL_W = NODE_W["video"] + 80
SEG_ROW_H = CARD_CHROME_H + 498 + 90
SEG_Y0 = -40
# 设定区（角色 / 场景 / 道具）：横铺在主链上方，按主体类型分带，每带 5 张折行
SETTING_COLS = 5
SETTING_X0 = -420
SETTING_COL_W = REF_W + 36
SETTING_GAP_Y = 40
SETTING_BLOCK_GAP = 48


def _ratio_wh(ratio: Any) -> tuple[float, float]:
    if not ratio or ratio == "adaptive":
        return 16.0, 9.0
    try:
        w, h = str(ratio).split(":")
        rw, rh = float(w), float(h)
        return (rw, rh) if rw > 0 and rh > 0 else (16.0, 9.0)
    except (TypeError, ValueError):
        return 16.0, 9.0


def media_height(width: int, ratio: Any) -> int:
    """媒体区像素高。超过 MEDIA_MAX_H 时前端等比收窄宽度（不裁画面），高度就是上限。"""
    a, b = _ratio_wh(ratio)
    return int(round(min((width - CARD_PAD_X) * b / a, MEDIA_MAX_H)))


def node_width(kind: str, data: dict[str, Any] | None = None) -> int:
    if kind == "image" and (data or {}).get("subject_kind"):
        return REF_W
    return NODE_W.get(kind, 300)


def card_height(kind: str, data: dict[str, Any] | None = None) -> int:
    """一张卡的预估高度：媒体高 + 卡片装饰。前端 cardHeight() 用同一公式。"""
    data = data or {}
    w = node_width(kind, data)
    if kind == "image":
        ratio = (
            data.get("aspect_ratio")
            or SUBJECT_ASPECT.get(str(data.get("subject_kind") or ""))
            or DEFAULT_ASPECT["image"]
        )
        return CARD_CHROME_H + media_height(w, ratio)
    if kind == "video":
        return CARD_CHROME_H + media_height(w, data.get("ratio") or DEFAULT_ASPECT["video"])
    if kind == "compose":
        return CARD_CHROME_H + media_height(w, DEFAULT_ASPECT["compose"])
    if kind == "text":
        return 300
    return 260


def layout_settings(items: list[dict[str, Any]]) -> tuple[list[dict[str, float]], float]:
    """设定区布局：角色 / 场景 / 道具各成一「带」，带内 5 列折行。

    混排会让 3:4 的立绘和 16:9 的场景挤在同一行，高度差一倍，看着像没对齐。
    返回每张的位置（y 从 0 开始）和总高，调用方再整体平移到主链上方。
    """
    order = {"character": 0, "scene": 1, "prop": 2}
    pos: list[dict[str, float]] = [{"x": 0.0, "y": 0.0} for _ in items]
    y = 0.0
    kinds = sorted({str(it.get("kind")) for it in items}, key=lambda k: order.get(k, 9))
    for kind in kinds:
        idxs = [i for i, it in enumerate(items) if str(it.get("kind")) == kind]
        if not idxs:
            continue
        h = max(card_height("image", items[i].get("data")) for i in idxs)
        rows = (len(idxs) + SETTING_COLS - 1) // SETTING_COLS
        for j, i in enumerate(idxs):
            col, row = j % SETTING_COLS, j // SETTING_COLS
            pos[i] = {"x": SETTING_X0 + col * SETTING_COL_W, "y": y + row * (h + SETTING_GAP_Y)}
        y += rows * (h + SETTING_GAP_Y) + SETTING_BLOCK_GAP
    return pos, y

KIND_LABEL = {k: v["label"] for k, v in cs.NODE_SPECS.items()}


def node_brief(node: dict[str, Any]) -> str:
    """一行摘要。给 Agent 看的，也用于运维结果回执。"""
    data = node.get("data") or {}
    kind = node.get("kind") or "unknown"
    if kind == "text":
        return str(data.get("title") or "文本")
    if kind == "asset":
        return str(data.get("name") or "素材") or "素材"
    if kind == "video":
        seg_no = data.get("segment_no")
        head = f"段{seg_no} · " if seg_no else ""
        return f"{head}视频 · {data.get('duration') or 5}s · {data.get('ratio') or '9:16'}"
    if kind == "image":
        # 设定图（角色/场景/道具）靠 title 区分，光给模型名 Agent 分不清谁是谁
        return str(data.get("title") or f"图片 · {data.get('model') or 'gpt-image-2'}")
    return KIND_LABEL.get(kind, kind)


def _size_of(kind: str, data: dict[str, Any] | None = None) -> tuple[int, int]:
    return node_width(kind, data), card_height(kind, data)


def auto_position(
    nodes: list[dict[str, Any]], kind: str, *, after: str | None = None
) -> dict[str, float]:
    """没给坐标时的落点。

    两种语义，按有没有 `after` 区分：
    - `after` 有值 → 贴在它右侧同一行（继续一条链）
    - 没有         → 另起一行，从最左边开始（新分支 / 新一段）
      旧的「一律排到最右」会把新节点接到主链尾巴后面，看起来像同一条链，
      但语义上是无关的节点 —— 分行更像人在画布上摆东西。
    """
    if after:
        anchor = next((n for n in nodes if n.get("id") == after), None)
        if anchor is not None:
            aw, _ = _size_of(
                str(anchor.get("kind") or "unknown"), anchor.get("data") or {}
            )
            pos = anchor.get("position") or {}
            return {"x": float(pos.get("x", 0)) + aw + COL_GAP, "y": float(pos.get("y", 0))}
    if not nodes:
        return {"x": 0.0, "y": 0.0}

    left = min(float((n.get("position") or {}).get("x", 0)) for n in nodes)
    bottom = max(
        float((n.get("position") or {}).get("y", 0))
        + _size_of(str(n.get("kind") or ""), n.get("data") or {})[1]
        for n in nodes
    )
    return {"x": round(left), "y": round(bottom + ROW_GAP)}


def canvas_brief(canvas: Canvas, *, max_nodes: int = 60) -> dict[str, Any]:
    """画布摘要：够 Agent 判断现状，又不至于把上下文撑爆。"""
    doc = canvas.doc_json or cs.blank_doc()
    nodes = doc.get("nodes") or []
    edges = doc.get("edges") or []
    shown = nodes[:max_nodes]
    return {
        "canvas_id": canvas.id,
        "name": canvas.name,
        "revision": canvas.head_revision,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": [
            {
                "id": n.get("id"),
                "kind": n.get("kind"),
                "brief": node_brief(n),
                "x": round(float((n.get("position") or {}).get("x", 0))),
                "y": round(float((n.get("position") or {}).get("y", 0))),
                # 只回有内容的字段，空值不占 token
                **{
                    k: v
                    for k, v in {
                        "prompt": (str((n.get("data") or {}).get("prompt") or "")[:200] or None),
                        "content": (str((n.get("data") or {}).get("content") or "")[:200] or None),
                        "asset_id": (n.get("data") or {}).get("asset_id"),
                        "segment_id": (n.get("data") or {}).get("segment_id"),
                    }.items()
                    if v
                },
            }
            for n in shown
        ],
        "truncated": len(nodes) > len(shown),
        "edges": [
            {"id": e.get("id"), "source": e.get("source"), "target": e.get("target")}
            for e in edges[:120]
        ],
    }


async def apply_ops(
    session: AsyncSession,
    user: AppUser,
    canvas_id: str,
    ops: list[dict[str, Any]],
    *,
    base_revision: int | None = None,
    note: str = "ops",
) -> tuple[Canvas, dict[str, Any]]:
    """对画布做一批增删改连。一次读、一次写、一次快照。

    为什么是「批」：Agent 铺一条链要 3~5 个节点 + 同样多的连线，
    逐个调用会写出 5 个版本、5 次快照，历史面板直接糊掉。

    base_revision 不传就不校验（默认）—— Agent 侧读改写窗口只有毫秒级，
    强制带版本会让它每次都得先 get_canvas，反而更脆；要严格时再传。
    """
    if not isinstance(ops, list) or not ops:
        raise ValidationError("ops 不能为空", hint="至少给一个操作，如 add_node")

    canvas = await get_owned(session, user, canvas_id)
    if base_revision is not None and int(base_revision) != canvas.head_revision:
        raise Conflict(
            "画布已被改动，你的运维基于旧版本",
            detail={"your_base_revision": int(base_revision), "current_revision": canvas.head_revision},
            hint="重新 get_canvas 拿最新 revision 与节点 id，再提交一次",
        )

    doc = copy.deepcopy(canvas.doc_json or cs.blank_doc())
    nodes: list[dict[str, Any]] = doc.setdefault("nodes", [])
    edges: list[dict[str, Any]] = doc.setdefault("edges", [])
    by_id = {str(n.get("id")): n for n in nodes}

    report: dict[str, Any] = {
        "canvas_id": canvas.id,
        "added": [],
        "updated": [],
        "deleted": [],
        "edges_added": 0,
        "edges_removed": 0,
        "issues": [],
    }

    for idx, op in enumerate(ops):
        if not isinstance(op, dict):
            raise ValidationError(f"ops[{idx}] 不是对象")
        action = str(op.get("op") or "").strip()

        if action == "add_node":
            kind = str(op.get("kind") or "").strip()
            if kind not in cs.NODE_SPECS or kind == "unknown":
                raise ValidationError(
                    f"节点类型 `{kind}` 不支持",
                    detail={"valid_values": [k for k in cs.NODE_SPECS if k != "unknown" and k != "asset"]},
                    hint="常用：text / image / video；素材节点只能用已有 asset_id，别新建",
                )
            pos = op.get("position") if isinstance(op.get("position"), dict) else None
            if pos is None and (op.get("x") is not None or op.get("y") is not None):
                pos = {"x": op.get("x") or 0, "y": op.get("y") or 0}
            if pos is None:
                pos = auto_position(nodes, kind, after=str(op.get("after") or "") or None)

            raw = {
                "id": op.get("id") or cs._uid(),
                "kind": kind,
                "position": pos,
                "data": op.get("data") or {},
            }
            if str(raw["id"]) in by_id:
                raise ValidationError(
                    f"节点 id `{raw['id']}` 已存在",
                    hint="换一个 id，或对已有节点用 update_node",
                )
            node, issues = cs.normalize_node(raw)
            if issues:
                node["data"]["_issues"] = issues
                report["issues"] += [f"{node['id'][:8]}: {i}" for i in issues]
            nodes.append(node)
            by_id[node["id"]] = node
            report["added"].append(
                {"id": node["id"], "kind": kind, "brief": node_brief(node)}
            )

        elif action == "update_node":
            nid = str(op.get("id") or "")
            node = by_id.get(nid)
            if node is None:
                raise NotFound(f"节点 {nid} 不存在", hint="先 get_canvas 拿准确的节点 id")
            if isinstance(op.get("data"), dict):
                node["data"].update(op["data"])
            if isinstance(op.get("position"), dict):
                node["position"] = {
                    "x": round(cs._as_float(op["position"].get("x")), 2),
                    "y": round(cs._as_float(op["position"].get("y")), 2),
                }
            # 参数改了要重新过一遍枚举校验（例如把 duration 改成 40）
            checked, issues = cs.normalize_node(node)
            node.clear()
            node.update(checked)
            if issues:
                node["data"]["_issues"] = issues
                report["issues"] += [f"{nid[:8]}: {i}" for i in issues]
            report["updated"].append({"id": nid, "brief": node_brief(node)})

        elif action == "delete_node":
            nid = str(op.get("id") or "")
            node = by_id.pop(nid, None)
            if node is None:
                raise NotFound(f"节点 {nid} 不存在", hint="先 get_canvas 拿准确的节点 id")
            nodes.remove(node)
            keep = [e for e in edges if e.get("source") != nid and e.get("target") != nid]
            report["edges_removed"] += len(edges) - len(keep)
            edges[:] = keep
            report["deleted"].append({"id": nid, "brief": node_brief(node)})

        elif action == "connect":
            src = str(op.get("source") or "")
            dst = str(op.get("target") or "")
            if src not in by_id or dst not in by_id:
                raise NotFound(
                    "连线指向的节点不存在",
                    detail={"source": src, "target": dst, "existing": list(by_id)[:20]},
                )
            if any(e.get("source") == src and e.get("target") == dst for e in edges):
                continue  # 幂等：重复连线直接跳过，不报错
            _, outs = cs.node_data_types(by_id[src])
            edge, issues = cs.normalize_edge(
                {
                    "source": src,
                    "target": dst,
                    "sourceHandle": "out",
                    "targetHandle": "in",
                    "data": {"source_type": str(op.get("source_type") or (outs[0] if outs else "FILE"))},
                },
                by_id,
            )
            if edge is None:
                report["issues"] += issues
                continue
            edges.append(edge)
            report["edges_added"] += 1
            if issues:
                report["issues"] += issues

        elif action == "disconnect":
            eid = str(op.get("edge_id") or "")
            src = str(op.get("source") or "")
            dst = str(op.get("target") or "")
            before = len(edges)
            edges[:] = [
                e
                for e in edges
                if not (
                    (eid and e.get("id") == eid)
                    or (not eid and e.get("source") == src and e.get("target") == dst)
                )
            ]
            report["edges_removed"] += before - len(edges)

        else:
            raise ValidationError(
                f"不支持的操作 `{action}`",
                detail={"valid_values": ["add_node", "update_node", "delete_node", "connect", "disconnect"]},
            )

    normalized, issues = cs.normalize_doc(doc)
    if issues:
        report["issues"] += issues
    canvas.doc_json = normalized
    canvas.head_revision += 1
    canvas.node_count = len(normalized["nodes"])
    canvas.edge_count = len(normalized["edges"])
    canvas.last_saved_at = utcnow()
    await _snapshot(session, canvas, note=note[:160], created_by=user.id)
    await session.commit()
    await session.refresh(canvas)

    # 去重，别把同一条提示回给模型三次
    report["issues"] = list(dict.fromkeys(report["issues"]))
    report.update(
        {
            "revision": canvas.head_revision,
            "node_count": canvas.node_count,
            "edge_count": canvas.edge_count,
            "next_step": "需要的话继续用 apply_canvas_ops 补节点/连线；改完可以 get_canvas 核对",
        }
    )
    return canvas, report


# ---------------- 按预设重排（把比例预设落到已有画布上） ----------------


def _node_xy(node: dict[str, Any]) -> tuple[float, float]:
    pos = node.get("position") or {}
    return float(pos.get("x", 0)), float(pos.get("y", 0))


def plan_relayout(doc: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """按节点比例预设，把「剧本 / 段 / 设定图」三类自动节点重新摆一遍。

    只动这三类；用户手放的素材、合成、Agent 节点原地不动 —— 重排是「对齐网格」，
    不是「清空画布重来」，所以位置没变的节点不会产生 op（幂等，不会白推一版）。
    """
    nodes = doc.get("nodes") or []
    texts = [
        n
        for n in nodes
        if n.get("kind") == "text" and (n.get("data") or {}).get("episode_id")
    ]
    segs = [
        n
        for n in nodes
        if n.get("kind") == "video" and (n.get("data") or {}).get("segment_no") is not None
    ]
    segs.sort(
        key=lambda n: (
            int((n.get("data") or {}).get("segment_no") or 0),
            str(n.get("id") or ""),
        )
    )
    settings = [
        n
        for n in nodes
        if n.get("kind") == "image" and (n.get("data") or {}).get("subject_kind")
    ]

    target: dict[str, dict[str, float]] = {}
    for t in texts:
        target[str(t["id"])] = {"x": -420.0, "y": float(SEG_Y0)}
    for i, n in enumerate(segs):
        col, row = i % SEG_COLS, i // SEG_COLS
        target[str(n["id"])] = {
            "x": float(120 + col * SEG_COL_W),
            "y": float(SEG_Y0 + row * SEG_ROW_H),
        }
    if settings:
        # 用「对齐后的画幅」算行高：老画布还是 1:1 的卡，按旧比例算会多留一截空白
        items = []
        for n in settings:
            d = dict(n.get("data") or {})
            want = SUBJECT_ASPECT.get(str(d.get("subject_kind") or ""))
            if want:
                d["aspect_ratio"] = want
            items.append({"kind": str(d.get("subject_kind") or ""), "data": d})
        positions, total_h = layout_settings(items)
        top = setting_block_top(total_h)
        for n, pos in zip(settings, positions):
            target[str(n["id"])] = {"x": pos["x"], "y": round(pos["y"] + top, 2)}

    ops: list[dict[str, Any]] = []
    by_id = {str(n.get("id")): n for n in nodes}
    ratio_fixed: list[str] = []
    for nid, xy in target.items():
        node = by_id.get(nid)
        if node is None:
            continue
        cx, cy = _node_xy(node)
        patch: dict[str, Any] = {}
        if abs(cx - xy["x"]) >= 1 or abs(cy - xy["y"]) >= 1:
            patch["position"] = xy
        # 设定图顺手对齐到画幅预设：老画布里的角色还是 1:1，不改就白重排了
        data = node.get("data") or {}
        kind = str(data.get("subject_kind") or "")
        want = SUBJECT_ASPECT.get(kind)
        if want and str(data.get("aspect_ratio") or "") != want:
            patch["data"] = {"aspect_ratio": want}
            ratio_fixed.append(str(data.get("title") or kind))
        if patch:
            ops.append({"op": "update_node", "id": nid, **patch})

    return ops, {
        "episode_nodes": len(texts),
        "segments": len(segs),
        "settings": len(settings),
        "moved": sum(1 for o in ops if "position" in o),
        "ratio_fixed": ratio_fixed,
        "layout": {
            "seg_cols": SEG_COLS,
            "seg_col_w": SEG_COL_W,
            "seg_row_h": SEG_ROW_H,
            "setting_cols": SETTING_COLS,
            "setting_col_w": SETTING_COL_W,
        },
    }


async def relayout_canvas(
    session: AsyncSession, user: AppUser, canvas_id: str
) -> tuple[Canvas, dict[str, Any]]:
    """一键按预设重排。位置本来就对的画布会返回 moved=0 且不产生新版本。"""
    canvas = await get_owned(session, user, canvas_id)
    ops, summary = plan_relayout(canvas.doc_json or {})
    if not ops:
        summary["revision"] = canvas.head_revision
        summary["changed"] = False
        return canvas, summary
    canvas, report = await apply_ops(
        session, user, canvas_id, ops, note="relayout by preset"
    )
    summary["revision"] = canvas.head_revision
    summary["changed"] = True
    summary["report"] = report
    return canvas, summary
