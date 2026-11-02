"""用 sd-asset-engine 把规则解析结果升级为可生产的三清单。

规则解析器只负责忠实结构化原文；人物真伪、母场景归并、关键道具筛选属于
美术指导语义判断，必须由漫剧老李资产技能完成。两层分开，避免模型改写正文。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.domain.models.script import ScriptEpisode, ScriptScene
from app.domain.services import activity_log, agent_service


SKILL_NAME = "sd-asset-engine"
MAX_SOURCE_CHARS = 110_000
_LEGACY_TIME_SUFFIX = re.compile(
    r"[·\s]+(?P<time>次日?(?:清晨|早|上午|中午|下午|傍晚|夜)|"
    r"翌日?(?:清晨|早|上午|中午|下午|傍晚|夜))$"
)
_BOUNDARY_ZONE_SUFFIXES = ("门口", "入口", "出口", "侧门", "后门", "门厅")
_MAHJONG_THEME_RE = re.compile(
    r"麻将|牌桌|牌墙|手牌|胡牌|杠牌|碰牌|换三张|定缺|血流成河|血战到底"
)
_MAHJONG_OPTIONAL_PROPS = (
    (
        re.compile(r"骰子|掷骰"),
        {
            "name": "麻将骰子",
            "aliases": ["麻将骰子", "骰子", "掷骰"],
            "desc": "麻将开局使用的一对骰子，固定点数样式、材质、尺寸与磨损状态。",
            "priority": "high",
            "theme": "mahjong",
        },
    ),
    (
        re.compile(r"筹码|计分牌|积分牌|筹码盒"),
        {
            "name": "麻将计分筹码",
            "aliases": ["麻将计分筹码", "筹码", "计分牌", "积分牌", "筹码盒"],
            "desc": "本剧麻将对局使用的计分筹码与收纳盒，固定颜色分值、数量层级和摆放规则。",
            "priority": "high",
            "theme": "mahjong",
        },
    ),
)


def _json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip().replace("```json", "").replace("```", "")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("资产智能体没有返回 JSON 对象")
    value = json.loads(text[start : end + 1], strict=False)
    if not isinstance(value, dict):
        raise ValueError("资产智能体返回的根节点不是对象")
    return value


def _skill_brief() -> str:
    path = Path(settings.skills_root) / SKILL_NAME / "references" / "three-list-extraction.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    # 三清单的归类标准和同场景归并规则是本任务所需权威；提示词模板留到出图时再读。
    keep: list[str] = []
    for heading in ("## 二、核心原则", "## 七、特殊场景处理规则"):
        start = text.find(heading)
        if start < 0:
            continue
        tail = text[start:]
        next_heading = tail.find("\n## ", len(heading))
        keep.append(tail[: next_heading if next_heading > 0 else len(tail)])
    return "\n\n".join(keep)[:18_000]


def _scene_text(scene: ScriptScene) -> str:
    lines: list[str] = []
    for beat in scene.beats or []:
        who = "、".join(str(x) for x in (beat.characters_json or []) if str(x).strip())
        body = (beat.dialogue or beat.action or beat.stage_note or "").strip()
        if body:
            lines.append(f"{who + '：' if who else ''}{body}"[:260])
    return "\n".join(lines)


def _scene_asset_excerpt(scene: ScriptScene, limit: int = 320) -> str:
    """保留全场首尾资产证据，同时控制 40 集输入量，避免慢模型超时。"""
    text = _scene_text(scene)
    if len(text) <= limit:
        return text
    head = max(1, int(limit * 0.72))
    tail = max(1, limit - head - 1)
    return f"{text[:head]}…{text[-tail:]}"


def _source_document(episodes: list[ScriptEpisode]) -> tuple[str, set[str], set[str]]:
    cast_names: set[str] = set()
    locations: set[str] = set()
    cast_rows: dict[str, dict[str, Any]] = {}
    lines: list[str] = ["【规则解析器给出的候选；候选可能含误报，必须按正文重新判定】"]
    for episode in episodes:
        for item in episode.cast_json or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            cast_names.add(name)
            current = cast_rows.setdefault(name, {})
            for source_name in _clean_names(item.get("source_names")):
                cast_names.add(source_name)
                cast_rows.setdefault(source_name, {})
            for key in ("role", "desc"):
                value = str(item.get(key) or "").strip()
                if value and not current.get(key):
                    current[key] = value
    for name, item in cast_rows.items():
        lines.append(f"人物候选｜{name}｜{item.get('role', '')}｜{item.get('desc', '')}")
    lines.append("\n【逐集逐场原文】")
    for episode in episodes:
        lines.append(f"\n# EP{episode.episode_no:03d} {episode.title}")
        for scene in episode.scenes or []:
            # 兼容旧版解析器曾把「刘伯家·次日上午」整体写入 location 的数据。
            # 新上传不会再产生这种记录；重新拆解时顺手修回地点/时间，避免生成伪场景资产。
            raw = str(scene.location or "").strip()
            match = _LEGACY_TIME_SUFFIX.search(raw)
            if match:
                scene.location = raw[: match.start()].strip(" ·")
                scene.time_of_day = scene.time_of_day or match.group("time").replace("次上午", "次日上午")
            raw_location = str(scene.location or "").strip()
            if raw_location:
                locations.add(raw_location)
            lines.append(
                f"## EP{episode.episode_no:03d}-SC{scene.scene_no:02d}｜"
                f"{scene.int_ext}·{raw_location}·{scene.time_of_day}"
            )
            lines.append(_scene_asset_excerpt(scene))
    return "\n".join(lines)[:MAX_SOURCE_CHARS], cast_names, locations


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _clean_names(value: Any) -> list[str]:
    out: list[str] = []
    for item in _list(value):
        name = str(item or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def _common_prefix_len(left: str, right: str) -> int:
    size = 0
    for a, b in zip(left, right, strict=False):
        if a != b:
            break
        size += 1
    return size


def _normalise_result(
    raw: dict[str, Any], *, candidate_names: set[str], source_locations: set[str]
) -> dict[str, list[dict[str, Any]]]:
    characters: list[dict[str, Any]] = []
    for item in _list(raw.get("characters")):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        sources = [n for n in _clean_names(item.get("source_names")) if n in candidate_names]
        if name in candidate_names and name not in sources:
            sources.insert(0, name)
        if not name or not sources:
            continue
        characters.append(
            {
                "name": name[:64],
                "source_names": sources,
                "role": str(item.get("role") or "")[:128],
                "desc": str(item.get("desc") or "")[:2000],
                "kind": str(item.get("kind") or "character")[:24],
            }
        )

    scenes: list[dict[str, Any]] = []
    claimed: set[str] = set()
    for item in _list(raw.get("scenes")):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        aliases = [x for x in _clean_names(item.get("source_locations")) if x in source_locations]
        aliases = [x for x in aliases if x not in claimed]
        if not name or not aliases:
            continue
        claimed.update(aliases)
        zones_raw = item.get("zones") if isinstance(item.get("zones"), dict) else {}
        scenes.append(
            {
                "name": name[:128],
                "source_locations": aliases,
                "zones": {str(k)[:128]: str(v)[:128] for k, v in zones_raw.items()},
                "desc": str(item.get("desc") or "")[:8000],
            }
        )
    # 模型漏掉的地点不能从系统消失，保守地各自成为母场景。
    for location in sorted(source_locations - claimed):
        scenes.append(
            {"name": location, "source_locations": [location], "zones": {}, "desc": ""}
        )

    # “赛场门口 / 赛场中心”“刘伯家门口 / 刘伯家”是同一建筑的边界区。
    # 模型偶尔会把边界区单列；按共同专名并回已有母场景，保持入口/出口空间连续。
    for boundary in list(scenes):
        if not boundary["name"].endswith(_BOUNDARY_ZONE_SUFFIXES):
            continue
        targets = [
            item
            for item in scenes
            if item is not boundary
            and not item["name"].endswith(_BOUNDARY_ZONE_SUFFIXES)
            and _common_prefix_len(boundary["name"], item["name"]) >= 2
        ]
        if not targets:
            continue
        target = max(targets, key=lambda item: len(item["source_locations"]))
        for alias in boundary["source_locations"]:
            if alias not in target["source_locations"]:
                target["source_locations"].append(alias)
            target["zones"].setdefault(alias, next((s for s in _BOUNDARY_ZONE_SUFFIXES if alias.endswith(s)), "边界区"))
        if boundary["desc"] and boundary["desc"] not in target["desc"]:
            target["desc"] = "；".join(x for x in (target["desc"], boundary["desc"]) if x)
        scenes.remove(boundary)

    props: list[dict[str, Any]] = []
    for item in _list(raw.get("props")):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        aliases = _clean_names(item.get("aliases"))
        if name and name not in aliases:
            aliases.insert(0, name)
        if not name or not aliases:
            continue
        priority = str(item.get("priority") or "medium")[:16]
        # low 通常是水、扫帚、衣服等场景自带物，不值得单独生产一张道具设定图。
        if priority == "low":
            continue
        props.append(
            {
                "name": name[:128],
                "aliases": aliases[:20],
                "desc": str(item.get("desc") or "")[:2000],
                "priority": priority,
            }
        )
    return {"characters": characters, "scenes": scenes, "props": props}


def _ensure_theme_props(props: list[dict[str, Any]], corpus: str) -> list[dict[str, Any]]:
    """Gameplay systems are production assets even when the model mistakes them for ordinary decor."""
    if not _MAHJONG_THEME_RE.search(corpus):
        return props
    required: list[dict[str, Any]] = [
        {
            "name": "麻将牌组",
            "aliases": ["麻将牌组", "麻将牌", "麻将", "牌墙", "手牌", "牌面", "换三张", "定缺"],
            "desc": "完整麻将牌组，锁定牌背颜色、万筒条与字牌样式、牌面尺寸和磨损；牌墙、手牌、弃牌区中的同一张牌保持一致。",
            "priority": "high",
            "theme": "mahjong",
        },
        {
            "name": "麻将桌与牌墙布局",
            "aliases": ["麻将桌与牌墙布局", "麻将桌", "牌桌", "麻将机", "自动麻将机"],
            "desc": "四人麻将桌生产资产，锁定桌面材质、四方座位、牌墙方位、弃牌区、庄位与操作区域，服务俯视和多机位连续性。",
            "priority": "high",
            "theme": "mahjong",
        },
    ]
    required.extend(item for pattern, item in _MAHJONG_OPTIONAL_PROPS if pattern.search(corpus))
    existing = {str(item.get("name") or "").strip() for item in props}
    existing_aliases = {
        str(alias).strip()
        for item in props
        for alias in item.get("aliases") or []
        if str(alias).strip()
    }
    for item in required:
        if item["name"] in existing or any(alias in existing_aliases for alias in item["aliases"]):
            continue
        props.append(item)
    return props


def _episode_corpus(episode: ScriptEpisode) -> str:
    return "\n".join(
        [episode.title or ""]
        + [
            f"{scene.location}\n{_scene_text(scene)}"
            for scene in episode.scenes or []
        ]
    )


def _existing_scene_groups(episodes: list[ScriptEpisode]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for episode in episodes:
        for scene in episode.scenes or []:
            master = str(scene.asset_location or "").strip()
            alias = str(scene.location or "").strip()
            if not master or not alias:
                continue
            item = grouped.setdefault(
                master,
                {"name": master, "source_locations": [], "zones": {}, "desc": ""},
            )
            if alias not in item["source_locations"]:
                item["source_locations"].append(alias)
            zone = str(scene.asset_zone or "").strip()
            if zone:
                item["zones"][alias] = zone
            if scene.asset_description and not item["desc"]:
                item["desc"] = str(scene.asset_description)
    return list(grouped.values())


def _candidate_profiles(episodes: list[ScriptEpisode]) -> dict[str, dict[str, str]]:
    profiles: dict[str, dict[str, str]] = {}
    for episode in episodes:
        for item in episode.cast_json or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            sources = _clean_names(item.get("source_names")) or ([name] if name else [])
            for source_name in sources:
                profiles.setdefault(
                    source_name,
                    {
                        "name": source_name,
                        "role": str(item.get("role") or ""),
                        "desc": str(item.get("desc") or ""),
                        "kind": str(item.get("kind") or "character"),
                    },
                )
    return profiles


def _scene_evidence(episodes: list[ScriptEpisode]) -> str:
    rows: dict[str, list[str]] = {}
    for episode in episodes:
        for scene in episode.scenes or []:
            location = str(scene.location or "").strip()
            if not location:
                continue
            bucket = rows.setdefault(location, [])
            if len(bucket) < 2:
                body = _scene_text(scene).replace("\n", " ")[:220]
                bucket.append(f"EP{episode.episode_no}: {body}")
    return "\n".join(f"{name}｜{' / '.join(items)}" for name, items in sorted(rows.items()))


async def _refine_scene_groups(
    client: Any,
    *,
    episodes: list[ScriptEpisode],
    source_locations: set[str],
    initial: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    response = await client.complete(
        [
            {
                "role": "system",
                "content": (
                    "你只执行漫剧老李 sd-asset-engine 的场景母空间归并复核。"
                    "同一建筑的简称、门口、门厅、柜台、后堂、牌桌、走廊、接待室、"
                    "档案室、设备间、候场区、观众区、海选/复赛/决赛区域必须归为一个母场景，"
                    "通过 zones 保留子区域；只有确实不连通的物理地址才能单独建资产。"
                    "每个原场头必须且只能出现一次。只输出 JSON："
                    '{"scenes":[{"name":"母场景","source_locations":["原场头"],'
                    '"zones":{"原场头":"子区域"},"desc":"可执行空间结构"}]}。'
                    "不要人物、道具、Markdown 或解释。"
                ),
            },
            {
                "role": "user",
                "content": (
                    "原场头：\n- "
                    + "\n- ".join(sorted(source_locations))
                    + "\n\n初版分组（需要消除碎片）：\n"
                    + json.dumps(initial, ensure_ascii=False)
                    + "\n\n正文证据：\n"
                    + _scene_evidence(episodes)
                ),
            },
        ],
        temperature=0.1,
        timeout_s=150,
        label="漫剧老李 · 母场景归并复核",
    )
    return _normalise_result(
        _json_object(response.content),
        candidate_names=set(),
        source_locations=source_locations,
    )["scenes"]


async def analyze_project_assets(
    session: Any, *, project_id: str, model: str | None = None
) -> dict[str, Any]:
    episodes = list(
        await session.scalars(
            select(ScriptEpisode)
            .where(ScriptEpisode.project_id == project_id)
            .order_by(ScriptEpisode.episode_no)
            .options(selectinload(ScriptEpisode.scenes).selectinload(ScriptScene.beats))
        )
    )
    if not episodes:
        raise ValueError("项目还没有可拆解的剧本正文")
    previous_scenes = _existing_scene_groups(episodes)
    candidate_profiles = _candidate_profiles(episodes)
    source, candidate_names, source_locations = _source_document(episodes)
    client = await agent_service._client_for(session, model)
    activity_log.record(
        "asset",
        "漫剧老李三清单拆解",
        f"开始 · {len(episodes)} 集 · {len(candidate_names)} 个人物候选 · "
        f"{len(source_locations)} 个原始场头 · model={client.model}",
        status="pending",
        project_id=project_id,
        meta={"skill": SKILL_NAME, "stage": "three_list_extraction", "model": client.model},
    )
    response = await client.complete(
        [
            {
                "role": "system",
                "content": (
                    "你正在执行漫剧老李 sd-asset-engine 的 Step 1~3 三清单提取。"
                    "只做资产语义拆解，不改写剧本，不生成生图提示词。\n"
                    "人物：剔除动作说明、统计标签、镜头文字等伪人物；群众可建群像。"
                    "desc 必须覆盖年龄、性别、肤色、发型发色、五官、服装；原文不足时标注最小推导。\n"
                    "场景：同一物理空间的简称、子区域、昼夜版本归为一个母场景；"
                    "source_locations 必须逐字使用输入场头，zones 记录每个原始场头对应子区域。"
                    "输出前必须做一次归并复核：名称只差门口/门厅/柜台/后堂/牌桌/走廊/"
                    "接待室/候场区/观众区/海选/复赛/决赛等子区域或赛事阶段时，"
                    "只要正文表明属于同一建筑，就必须并到同一个母场景，不能各自建资产。"
                    "例如‘周记茶室/茶室/茶室门厅/茶室柜台’应只保留一个母场景；"
                    "‘赛场报到处/海选牌桌/复赛牌桌/决赛候场区’若属于同一赛事中心，"
                    "也应只保留一个母场景。每个输入场头必须且只能出现一次。\n"
                    "道具：只保留需要独立制作、会影响情节或连续性的可移动物件；"
                    "题材核心玩法物件必须保留为 high：麻将题材至少包含麻将牌组、麻将桌与牌墙布局；"
                    "正文出现骰子、筹码或计分牌时也必须分别列出，不能按普通布景过滤；"
                    "抽象名词、动作、分数、规则概念不能当道具；"
                    "书名号中的视频标题、作品名、章节名、文件名也不是道具，"
                    "除非正文明确描述角色拿取、翻阅或交接对应的实体物件。\n"
                    "只输出 JSON："
                    '{"characters":[{"name":"","source_names":[""],"role":"","desc":"","kind":"character|group"}],'
                    '"scenes":[{"name":"","source_locations":[""],"zones":{"原场头":"子区域"},"desc":""}],'
                    '"props":[{"name":"","aliases":["正文叫法"],"desc":"","priority":"high|medium|low"}]}。'
                    "不要 Markdown，不要解释。\n\n以下是技能权威摘录：\n" + _skill_brief()
                ),
            },
            {"role": "user", "content": source},
        ],
        temperature=0.2,
        timeout_s=300,
        label="漫剧老李 · 三清单资产拆解",
    )
    result = _normalise_result(
        _json_object(response.content),
        candidate_names=candidate_names,
        source_locations=source_locations,
    )
    result["props"] = _ensure_theme_props(result["props"], source)
    # 智能体可以把多人合为群像，但不能让规则解析确认的人物从资产清单消失。
    covered_names = {
        source_name
        for item in result["characters"]
        for source_name in item["source_names"]
    }
    for source_name in sorted(candidate_names - covered_names):
        profile = candidate_profiles.get(source_name)
        if not profile:
            continue
        result["characters"].append(
            {
                **profile,
                "source_names": [source_name],
            }
        )
    # 大模型在人物/道具/场景同轮输出时偶尔只按字面拆场，碎片率过高就用一个
    # 短上下文的场景专用复核收敛。已有更好的完整分组时则保留，保证重复执行不退化。
    previous_covered = {
        alias for item in previous_scenes for alias in item["source_locations"]
    }
    previous_complete = source_locations.issubset(previous_covered)
    if previous_complete and len(previous_scenes) < len(result["scenes"]):
        result["scenes"] = previous_scenes
    elif len(source_locations) >= 6 and len(result["scenes"]) / len(source_locations) > 0.35:
        try:
            refined = await _refine_scene_groups(
                client,
                episodes=episodes,
                source_locations=source_locations,
                initial=result["scenes"],
            )
        except Exception as exc:  # noqa: BLE001 - 复核失败不应丢弃已完成的三清单
            activity_log.record(
                "asset",
                "母场景归并复核未完成",
                f"保留初版结果 · {exc}",
                status="warn",
                project_id=project_id,
                meta={"skill": SKILL_NAME, "stage": "scene_refine", "model": client.model},
            )
        else:
            if 0 < len(refined) < len(result["scenes"]):
                result["scenes"] = refined
    if not result["characters"] or not result["scenes"]:
        raise ValueError("资产智能体返回的角色或场景清单为空")

    scene_map: dict[str, dict[str, Any]] = {}
    for item in result["scenes"]:
        for alias in item["source_locations"]:
            scene_map[alias] = item

    corpora = {episode.episode_no: _episode_corpus(episode) for episode in episodes}
    for episode in episodes:
        corpus = corpora[episode.episode_no]
        cast: list[dict[str, Any]] = []
        for item in result["characters"]:
            if any(source_name in corpus for source_name in item["source_names"]):
                cast.append(
                    {
                        "name": item["name"],
                        "role": item["role"],
                        "desc": item["desc"],
                        "kind": item["kind"],
                        "source_names": item["source_names"],
                    }
                )
        episode.cast_json = cast

        props: list[dict[str, Any]] = []
        for item in result["props"]:
            scene_no = next(
                (
                    int(scene.scene_no)
                    for scene in episode.scenes or []
                    if any(alias in _scene_text(scene) for alias in item["aliases"])
                    or (
                        item.get("theme") == "mahjong"
                        and _MAHJONG_THEME_RE.search(_scene_text(scene))
                    )
                ),
                0,
            )
            if scene_no:
                props.append(
                    {
                        "name": item["name"],
                        "desc": item["desc"],
                        "priority": item["priority"],
                        "scene_no": scene_no,
                    }
                )
        episode.props_json = props

        for scene in episode.scenes or []:
            semantic = scene_map.get(str(scene.location or "").strip())
            if semantic is None:
                continue
            scene.asset_location = semantic["name"]
            scene.asset_zone = semantic["zones"].get(scene.location, "")
            scene.asset_description = semantic["desc"]
    await session.flush()
    await session.commit()
    summary = {
        "characters": len(result["characters"]),
        "scenes": len(result["scenes"]),
        "props": len(result["props"]),
        "model": client.model,
        "skill": SKILL_NAME,
    }
    activity_log.record(
        "asset",
        "漫剧老李三清单完成",
        f"人物 {summary['characters']} · 场景 {summary['scenes']} · 关键道具 {summary['props']}",
        status="ok",
        project_id=project_id,
        meta=summary,
    )
    return summary
