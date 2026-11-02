"""设定图提示词：直接执行 `sd-asset-engine` 的 Step 4「按模板生成」。

原则：**模板是权威，代码只负责把模板原文喂进去 + 把占位符填上**。
不在这里另立字数、版式、风格标准 —— 那是技能的事。之前吃过教训：
为了「一张图一个主体」把角色的四格资产板压成单张立绘，等于把技能改写了。

唯一的人工约束是「只输出提示词正文」：模型爱加标题和解释，那部分必须清掉，
否则会一起被送给生图模型。

读不到技能 / 模型超时 → 回落内置模板，不能让这一步把出图卡死。
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.domain.models.script import ScriptEpisode, ScriptScene
from app.logging import get_logger

log = get_logger(__name__)

# 同一「类型+名字+描述+画幅」生成的提示词进程内缓存：
# 模板全文喂进去要 80 秒上下，重出图时不该再等一遍
_CACHE: dict[str, tuple[str, str]] = {}
_CACHE_MAX = 300
SUBJECT_PROMPT_REVISION = 5

SKILL_NAME = "sd-asset-engine"

# 每类从技能里截哪几节：文件 → 小节标题（按标题层级截到下一个同级标题）
_SOURCES: dict[str, list[tuple[str, list[str]]]] = {
    "character": [
        (
            "references/character-portrait-templates.md",
            # 「共用骨架」这个二级标题下其实是空的，正文在「〔角色名〕角色设定表」那一节的子标题里
            ["### 立绘提示词", "### 写实风格"],
        ),
    ],
    "scene": [
        ("references/scene-grid-template.md", ["## 二、模板正文（模式A / 模式B）"]),
    ],
    "prop": [
        ("references/prop-template.md", ["### 道具提示词", "### 多角度与细节要求"]),
    ],
}

_KIND_LABEL = {"character": "角色", "scene": "场景", "prop": "道具"}

# 与前端 nodePresets.subjectAspect 同一口径：角色/场景 16:9，道具 1:1
SUBJECT_ASPECT = {"character": "16:9", "scene": "16:9", "prop": "1:1"}

# H3 参考资料的场景空间合同。旧 sd-asset-engine 场景模板是 3×3 机位展示，无法可靠
# 约束真实反打的左右投影，也没有把平面图设为同一空间的权威拓扑。场景出图在这里
# 收敛成一张 2×2 设定板，并要求先写唯一布局表、再由布局推导四个视角。
_SCENE_SPATIAL_CONTRACT = """场景设定板只生成一张横向 16:9 的 2×2 四宫格图片，四格等大、边界清楚。
先读取“剧情空间硬约束”和原文动作依据，再建立一份唯一空间布局表。剧情动作所依赖的高度差、平台、楼梯、台阶、栏杆、落地区、追逐通道、出入口和遮挡位都属于必须落图的永久空间结构，不能为了画面整洁删掉，也不能只写在提示词里却不进入俯视平面图。采用局部坐标，平面图下方是主机位所在的前侧，上方是主机位看向的后侧，左、右是这张固定平面的左、右；逐项固定门窗、楼梯、栏杆、主要家具、固定标志物、通道和实际光源的数量、相对位置、占地、朝向与相邻关系。未知的普通位置只做最小设计补全，不新增没有剧情依据的关键设施。
左上为主视角平视全景：相机在前侧看向后侧，说明可见位置和遮挡。
右上为同一空间的真实反向平视全景：相机移到后侧看向前侧；平面左侧物体投影到画面右侧，平面右侧物体投影到画面左侧，前后距离反转。只改变摄影机，不水平翻转主视角，不移动或复制门窗、家具、通道和光源；在反打机位身后的物体允许不可见。
左下为 45°斜俯视全景：沿用主视角朝向，提高机位交代同一布局；可示意性移除遮挡视线的前侧墙体，但实际墙体、开口和陈设保持不变。
右下为同一空间的正交俯视平面布局图：使用相同轮廓、开口、物体真实占地和朝向，是前三格的正交投影，不是第四个独立设计，不补画前三格没有依据的陈设。
四格共享同一空间拓扑、建筑结构、材质、昼夜、天气、灯具状态与实际光源。可见数量服从遮挡，实际数量始终相同；光影随相机合理变化。外景沿用同一地块和道路的相对布局，不围成虚构室内空间。
无人环境空镜，不添加人物、人影、动物、文字标签、水印、尺寸数字或额外分格。整张板只用于空间与材质参考，不画成视频首帧。"""

# 母场景不是可直接拍摄的单一房间，而是全部子场景共用的空间总图。它要回答
# “体验厅从哪里进、办公室与走廊如何相邻、下一场能从哪扇门接过去”，因此不能
# 继续套子场景的四机位模板，也不能把若干子图拼成一个不存在的巨大开放空间。
_PARENT_SCENE_SPATIAL_CONTRACT = """母场景空间母版只生成一张横向 16:9 的 2×2 四宫格图片，四格等大、边界清楚；它是全部子场景的权威拓扑，不是可直接拍摄的泛化办公室空镜。
先读取已知描述中的全部子场景名称、功能和剧情空间硬约束，再建立唯一总平面。逐区固定外轮廓、面积关系、公共入口、前厅、主通道、转角、门洞及开启方向、相邻关系、人物可通行路线、实际光源和公共材质。每个子场景必须是边界明确且可从公共动线真实抵达的独立区域，不能把多个子场景参考图简单拼贴成一个巨大开放房间，不能让同一扇门通向互相冲突的位置。
左上为权威正交俯视总平面：完整展示全部子区域、公共入口、主通道、门洞方向与相邻关系；这是另外三格的唯一空间依据。不要文字标注，可用墙体、门洞、地面材质和固定陈设差异让区域可辨。
右上为从公共入口看向主通道的宽角平视全景：只展示从该机位实际可见的子区入口、前厅和走廊纵深，所有门位必须可在总平面追溯。
左下为从主通道远端反看公共入口的真实反向宽角全景：左右投影和前后距离随相机反转，不移动、复制或新增门窗、家具、灯具和通道。
右下为 45°剖切轴测总览：移除必要的顶板和遮挡墙以验证各子区之间的连接、墙体厚度、门洞、走廊和固定陈设；它是同一总平面的立体投影，不是第四套设计。
已确认子场景参考图是局部空间的硬约束：保留其中已锁定的门窗、建筑材质、实际光源、主要固定陈设和入口方向，并把这些局部结构合理嵌入总平面。子场景专属道具只留在所属区域，不扩散到公共区或其他子区。没有参考图的子区按剧本功能做最小设计补全。
四格共享同一建筑结构、材质体系、昼夜、天气、灯具状态与实际光源。无人环境空镜，不添加人物、人影、动物、文字标签、水印、尺寸数字或额外分格。整张板只用于母子场景的空间接线与连续性约束，不画成视频首帧。"""


def _is_parent_scene_desc(desc: str) -> bool:
    return "资产层级：这是母场景" in desc or "空间母版" in desc

_VERTICAL_FALL_RE = re.compile(
    r"下坠|坠落|跌落|摔下|跳下|跃下|掉下去|"
    r"(?:从|由).{0,16}(?:平台|高台|台阶|楼梯|二层|楼上|上层|栏杆|边缘).{0,12}(?:落下|掉下|摔下|跳下|跃下|坠下)|"
    r"(?:人|身体|身子|身影|他|她).{0,8}(?:落下|掉下|坠下)"
)
_LEVEL_RE = re.compile(r"平台|高台|台阶|楼梯|二层|楼上|楼下|上层|下层")
_BOUNDARY_RE = re.compile(
    r"栏杆|扶手|翻越|攀爬|"
    r"(?:平台|高台|悬崖|天台|台阶|井口|坑口).{0,6}边缘|"
    r"边缘.{0,6}(?:平台|高台|悬崖|天台|栏杆|井口|坑口)"
)
_ROUTE_RE = re.compile(r"追逐|追赶|逃跑|逃生|撤离|冲出|冲进|跑向|穿过|通道|走廊|出口|入口|转角")
_COVER_RE = re.compile(r"躲在|藏在|藏身|掩体|遮挡位|作为遮挡")
_FUNCTIONAL_SETPIECE_RE = re.compile(
    r"麻将|牌桌|牌墙|弃牌|胡牌|碰牌|杠牌|规则牌|规则卡|"
    r"直播|摄像机|摄影机|机位|清洁车|推车|"
    r"办公桌|会议桌|柜台|前台|显示屏|大屏|货架|座椅|椅子"
)
_SPATIAL_ACTION_RE = re.compile(
    r"下坠|坠落|跌落|摔下|跳下|跃下|掉下去|平台|高台|台阶|楼梯|二层|楼上|楼下|上层|下层|"
    r"栏杆|扶手|翻越|攀爬|悬崖|天台|井口|坑口|追逐|追赶|逃跑|逃生|撤离|冲出|冲进|跑向|"
    r"穿过|通道|走廊|出口|入口|转角|躲在|藏在|藏身|掩体|遮挡位"
)


def _derive_scene_requirements(text: str) -> list[str]:
    """把正文动作翻译为场景资产必须具备的空间结构。"""
    requirements: list[str] = []

    def add(value: str) -> None:
        if value not in requirements:
            requirements.append(value)

    if _VERTICAL_FALL_RE.search(text):
        add(
            "垂直动作成立：必须同时存在可辨认的上层平台或台阶边缘、固定栏杆或危险边、连接上下层的楼梯/通道，以及下层净空落地区；主视角、反打、斜俯视和俯视平面图都要对应同一组结构。"
        )
    if _LEVEL_RE.search(text):
        add("上下层关系成立：明确层级、高差、上下通行路径和平台边界，不能画成单层平地。")
    if _BOUNDARY_RE.search(text):
        add("边界动作成立：栏杆、扶手、可攀附边缘的位置和开口固定，并在平面图中可追溯。")
    if _ROUTE_RE.search(text):
        add("移动调度成立：保留连续、无死路的追逐/逃生路线，入口、出口、转角与主要通道不得被货架或家具封死。")
    if _COVER_RE.search(text):
        add("遮挡调度成立：提供位置固定、尺度合理的掩体或遮挡位，不临时移动主要陈设。")
    if re.search(r"麻将|牌桌|牌墙|弃牌|胡牌|碰牌|杠牌|规则牌|规则卡", text):
        add(
            "麻将剧情功能成立：固定麻将桌、四方座位、牌墙/弃牌可见区与规则展示位；保留人物进出、围观和摄影机取景通道，俯视平面图必须能验证相对位置。"
        )
    if re.search(r"直播|摄像机|摄影机|机位", text):
        add("拍摄功能成立：预留不穿帮的主机位、反打位与设备退让区，机位不能堵住人物入口和主要行动线。")
    if re.search(r"清洁车|推车", text):
        add("服务动线成立：入口到工作区保留清洁车/推车可连续通行的净宽，不与人物主调度线互相封堵。")
    return requirements


def _scene_contract_from_rows(rows: list[tuple[int, ScriptScene]]) -> dict[str, Any]:
    """把同名场景在全剧中的场次归并成一份可见、可复用的空间合同。"""
    evidence: list[str] = []
    all_spatial_actions: list[str] = []
    context: list[str] = []
    episodes: list[int] = []
    for episode_no, scene in rows:
        if episode_no not in episodes:
            episodes.append(episode_no)
        for item in (
            scene.int_ext,
            scene.time_of_day,
            getattr(scene, "asset_zone", ""),
            getattr(scene, "asset_description", ""),
            scene.dramatic_goal,
            scene.power_geometry,
        ):
            value = (item or "").strip()
            if value and value not in context:
                context.append(value)
        for beat in scene.beats:
            line = " ".join(
                value.strip()
                for value in (beat.action or "", beat.stage_note or "")
                if value and value.strip()
            )
            if not line or not (
                _SPATIAL_ACTION_RE.search(line) or _FUNCTIONAL_SETPIECE_RE.search(line)
            ):
                continue
            all_spatial_actions.append(line)
            marked = f"第{episode_no}集：{line[:180]}"
            if marked not in evidence and len(evidence) < 16:
                evidence.append(marked)
    corpus = "\n".join([*context, *all_spatial_actions])
    return {
        "requirements": _derive_scene_requirements(corpus),
        "evidence": evidence,
        "context": context[:8],
        "episodes": episodes,
        "scene_count": len(rows),
    }


async def scene_spatial_contracts(session: Any, project_id: str) -> list[dict[str, Any]]:
    """逐个原始场头返回空间分析，不再把子区域折叠成母场景一项。"""
    result = await session.execute(
        select(ScriptEpisode.episode_no, ScriptScene)
        .join(ScriptScene, ScriptScene.episode_id == ScriptEpisode.id)
        .where(ScriptEpisode.project_id == project_id)
        .order_by(ScriptEpisode.episode_no, ScriptScene.scene_no)
        .options(selectinload(ScriptScene.beats))
    )
    grouped: dict[str, list[tuple[int, ScriptScene]]] = {}
    for episode_no, scene in result.all():
        location = (scene.location or scene.asset_location or "").strip()
        if location:
            grouped.setdefault(location, []).append((episode_no, scene))
    return [
        {"location": location, **_scene_contract_from_rows(rows)}
        for location, rows in grouped.items()
    ]


async def _scene_description_from_script(
    session: Any,
    *,
    project_id: str,
    location: str,
    base_desc: str,
) -> str:
    """聚合同名场景的正文动作，避免资产图只画装修、无法承载剧情。"""
    rows = await session.execute(
        select(ScriptEpisode.episode_no, ScriptScene)
        .join(ScriptScene, ScriptScene.episode_id == ScriptEpisode.id)
        .where(
            ScriptEpisode.project_id == project_id,
            or_(
                ScriptScene.asset_location == location,
                ScriptScene.location == location,
            ),
        )
        .order_by(ScriptEpisode.episode_no, ScriptScene.scene_no)
        .options(selectinload(ScriptScene.beats))
    )
    scenes = list(rows.all())
    if not scenes:
        return base_desc

    contract = _scene_contract_from_rows(scenes)
    context = contract["context"]
    requirements = contract["requirements"]
    evidence = contract["evidence"]
    parent_names = list(
        dict.fromkeys(
            str(getattr(scene, "asset_location", "") or "").strip()
            for _, scene in scenes
            if str(getattr(scene, "asset_location", "") or "").strip()
        )
    )
    zones = list(
        dict.fromkeys(
            str(getattr(scene, "asset_zone", "") or "").strip()
            for _, scene in scenes
            if str(getattr(scene, "asset_zone", "") or "").strip()
        )
    )
    is_child = any(
        str(getattr(scene, "location", "") or "").strip() == location
        and str(getattr(scene, "asset_location", "") or "").strip()
        and str(getattr(scene, "asset_location", "") or "").strip() != location
        for _, scene in scenes
    )
    hierarchy = ""
    if is_child:
        hierarchy = (
            f"资产层级：这是子场景“{location}”的可执行空间设定板，所属母场景为"
            f"“{' / '.join(parent_names[:3])}”。继承母场景的建筑材质、光线方向和统一风格，"
            "但必须优先画清本场入口、人物站位区、关键道具落位、行动通道和摄影区域；不能只给一个泛化母场景走廊。"
        )
    elif zones:
        hierarchy = (
            f"资产层级：这是母场景“{location}”的空间母版，负责锁定整体拓扑、材质、光线与子区连接。"
            f"需要容纳的子区域包括：{'、'.join(zones[:10])}；母图不替代各子场景的近景生产板。"
        )
    parts = [
        base_desc.strip(),
        hierarchy,
        f"场景用途与氛围：{'；'.join(context[:8])}" if context else "",
    ]
    if requirements:
        parts.append("剧情空间硬约束（必须进入建筑结构和俯视平面图）：" + "".join(requirements))
    if evidence:
        parts.append("原文动作依据（只提取空间条件，不在空镜里画人物）：" + "；".join(evidence))
    return "\n".join(part for part in parts if part)[:6000]


def subject_id(kind: str, name: str) -> str:
    """和前端的 subjectId 完全一致的 26 位稳定 id（FNV-1a 变体跑四轮）。

    智能体出设定图时要拿这个当 target_id，否则和前端点出来的不是同一张资产。
    """
    s = f"{kind}:{name}"
    out = ""
    for seed in range(4):
        h = (0x811C9DC5 ^ seed) & 0xFFFFFFFF
        for ch in s:
            h = ((h ^ (ord(ch) + seed)) * 0x01000193) & 0xFFFFFFFF
        out += f"{h:08x}"
    return out[:26].upper()

# 兜底模板：**照抄技能「立绘提示词 / 九宫格 / 道具提示词」的骨架**，
# 只是把模型该填的占位符用已知描述补上。
# 早先这里是前端那三行「单人全身立绘，正面平视，中性灰背景」，等于把技能的
# 四格资产板、三件套、反漂移全丢了 —— 一旦模型超时回落，用户看到的就是旧提示词。
# 现在即使回落，版式仍是技能的版式。
_FALLBACK = {
    "character": (
        "角色设定图：{name}。真人 6.5~7.5 头身，人物本体 + 身上配饰，不携带、不手持、不放置任何独立道具。"
        "全图共 4 格，横向并排：① 面部特写（全图唯一清晰脸）② 正面全身 ③ 90°侧面全身 ④ 背面全身，"
        "仅此 4 格，不设独立大主图、不重复任何视角、不出现第 5 格。②③④ 三格均为无脸全身立绘："
        "头顶至鞋全部入画（含鞋袜、含头，不裁脚、不裁头、不截断、不露底），面部不刻画任何五官，"
        "身体直立、无任何动作姿态。身份外观三件套：职业标识物（一眼认出行当的硬标识）、"
        "服装形制与材质（形制 + 材质 + 磨损 + 标志色）、气质体态写进身体（长期职业塑造的身体习惯）。"
        "已知外观：{desc}"
    ),
    "scene": (
        "场景设定图：{name}。" + _SCENE_SPATIAL_CONTRACT + "已知描述：{desc}"
    ),
    "prop": (
        "道具设定图：{name}。四格多角度并置：正面、侧面、背面、关键细节特写，同一件器物、比例一致。"
        "单件静物，不出现人手、不出现人物，形制与材质清晰，磨损与使用痕迹可辨。"
        "已知描述：{desc}"
    ),
}
_RATIO_TEXT = {
    "1:1": "方形构图",
    "16:9": "横向构图",
    "9:16": "竖向构图",
    "4:3": "横幅构图",
    "3:4": "竖幅构图",
}

# 模板整节可能很长（角色立绘那节 ~5K，含三件套/反漂移清单/脸型五官发型服装配饰）
MAX_SECTION_CHARS = 7000
MAX_BRIEF_CHARS = 11000
# 角色那套（四格资产板 + 三件套 + 反漂移清单）实测要写 2000 字，这个模型端点对长输出
# 很慢 / 被限流排队，150 秒经常回不来（日志里连着超时）。提到 300 秒：慢的时候也够用，
# 真超时也不会让人干等 —— 直接回技能骨架版（四格 + 三件套都在），不是那三行旧模板。
LLM_TIMEOUT_S = 300


def _slice_section(text: str, heading: str, limit: int = MAX_SECTION_CHARS) -> str:
    """按标题取一节：截到下一个同级或更高级标题为止（子标题包含在内）。"""
    idx = text.find(heading)
    if idx < 0:
        return ""
    level = len(heading) - len(heading.lstrip("#"))
    rest = text[idx + len(heading) :]
    cut = len(rest)
    for m in re.finditer(r"\n(#{1,6})\s", rest):
        if len(m.group(1)) <= level:
            cut = m.start()
            break
    return rest[:cut].strip()[:limit]


def skill_dir() -> Path:
    return Path(settings.skills_root) / SKILL_NAME


def build_brief(kind: str) -> str:
    """拼模板原文；技能没装 / 文件缺失就返回空串（调用方走兜底）。"""
    if kind == "scene":
        return _SCENE_SPATIAL_CONTRACT
    root = skill_dir()
    if not root.exists():
        return ""
    parts: list[str] = []
    limit = MAX_SECTION_CHARS
    for rel, headings in _SOURCES.get(kind, []):
        path = root / rel
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for h in headings:
            chunk = _slice_section(text, h, limit)
            if chunk:
                parts.append(chunk)
    return "\n\n".join(parts)[:MAX_BRIEF_CHARS]


def fallback_prompt(kind: str, name: str, desc: str, ratio: str = "16:9") -> str:
    """技能骨架版兜底：版式、三件套、禁止项都还是技能那套，只是细节由已知描述补。"""
    normalized_desc = (desc or "").strip() or "（未提供，按角色定位合理补全）"
    if kind == "scene" and _is_parent_scene_desc(normalized_desc):
        body = f"场景设定图：{name}。{_PARENT_SCENE_SPATIAL_CONTRACT}已知描述：{normalized_desc}"
    else:
        body = _FALLBACK.get(kind, _FALLBACK["character"]).format(
            name=name, desc=normalized_desc
        )
    tail = "无多余装饰文字" if kind == "prop" else "无字幕、无水印、无文字、无多余肢体"
    return "。".join(
        x.strip("。") for x in (body, _RATIO_TEXT.get(ratio, ratio), "写实电影质感", tail) if x.strip()
    ) + "。"


def _clean(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"^\s*(提示词|Prompt)\s*[:：]\s*", "", t, flags=re.I)
    t = t.replace("**", "").replace("```", "").strip()
    t = re.sub(r"^\s*[-*]\s*", "", t, flags=re.M)
    t = re.sub(r"\n{2,}", "\n", t).strip()
    return t


async def generate(
    session: Any,
    *,
    kind: str,
    name: str,
    desc: str = "",
    ratio: str = "16:9",
    project_id: str | None = None,
) -> tuple[str, str, str]:
    """返回 (提示词, 来源, 兜底原因)。

    来源 = `skill:sd-asset-engine`（模型按模板写）/ `skill-skeleton`（技能骨架本地填充）；
    第三个值是回落原因，
    前端据此提示「这次没跑出技能模板，可以再点一次」——
    以前静默回落，用户看到的是旧模板，还以为新逻辑没生效。
    """
    kind = kind if kind in _KIND_LABEL else "character"
    name = (name or "").strip()
    if not name:
        return "", "builtin", "名字为空"

    if kind == "scene" and project_id:
        desc = await _scene_description_from_script(
            session,
            project_id=project_id,
            location=name,
            base_desc=desc,
        )

    key = f"r{SUBJECT_PROMPT_REVISION}|{kind}|{name}|{desc.strip()}|{ratio}"
    hit = _CACHE.get(key)
    if hit is not None:
        return hit[0], hit[1], ""

    brief = (
        _PARENT_SCENE_SPATIAL_CONTRACT
        if kind == "scene" and _is_parent_scene_desc(desc)
        else build_brief(kind)
    )
    if not brief:
        return fallback_prompt(kind, name, desc, ratio), "skill-skeleton", "技能模板没读到"

    system = (
        f"你在执行技能 `{SKILL_NAME}` 的 Step 4「按模板生成提示词」。\n\n"
        f"# 模板原文\n{brief}\n\n"
        "# 执行要求\n"
        "1. 严格照模板的结构与版式写，不要另立风格标准；场景必须先确定唯一布局，再由同一布局推导四格；\n"
        "1.1 场景的“剧情空间硬约束”优先级高于装饰美观；动作依赖的高差、平台、楼梯、栏杆、落地区和通道必须真实进入四个视图及平面图；\n"
        "2. 模板里所有 `〔…〕` 占位符都要替换成这个的具体值；缺的信息按模板的取值规则合理推断；\n"
        "3. 模板里的 【xx】 小节标题、「必填」「二选一」「模式A / 模式B」「（模式A专用）」"
        "这类写给填表人看的指引，一律不要出现在结果里；结果必须是一段**连贯的提示词正文**，"
        "只保留最终画面要表达的内容（版式要求、外观细节、禁止项都要留，只是不要留框架和说明）；\n"
        "4. 只输出提示词正文，不要标题、不要编号、不要解释、不要 Markdown；\n"
        "5. 模板要求的禁止项（反漂移清单）必须原样保留在正文里。"
    )
    user = (
        f"{_KIND_LABEL[kind]}名：{name}\n"
        f"已知描述：{desc.strip() or '（没有现成描述，按模板的取值规则合理推断）'}\n"
        f"画幅：{_RATIO_TEXT.get(ratio, ratio)}（{ratio}）"
    )

    try:
        from app.domain.services import agent_service

        client = await agent_service._client_for(session, None)
        r = await asyncio.wait_for(
            client.complete(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0.5,
                timeout_s=LLM_TIMEOUT_S,
                label=f"生成{_KIND_LABEL[kind]}提示词 · {name}",
            ),
            timeout=LLM_TIMEOUT_S + 10,
        )
        text = _clean(r.content or "")
        if len(text) < 40:
            log.info("设定图提示词：模型输出过短（%s 字），走内置模板", len(text))
            return fallback_prompt(kind, name, desc, ratio), "skill-skeleton", "模型输出过短"
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        source = f"skill:{SKILL_NAME}+h3-spatial-contract" if kind == "scene" else f"skill:{SKILL_NAME}"
        _CACHE[key] = (text, source)
        return text, source, ""
    except Exception as exc:  # noqa: BLE001 - 提示词生成失败不能挡住出图
        log.warning("设定图提示词：生成失败，走内置模板（%s）", exc)
        return fallback_prompt(kind, name, desc, ratio), "skill-skeleton", str(exc) or "生成失败"
