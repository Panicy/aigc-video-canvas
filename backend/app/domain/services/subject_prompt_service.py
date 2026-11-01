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

from app.config import settings
from app.logging import get_logger

log = get_logger(__name__)

# 同一「类型+名字+描述+画幅」生成的提示词进程内缓存：
# 模板全文喂进去要 80 秒上下，重出图时不该再等一遍
_CACHE: dict[str, tuple[str, str]] = {}
_CACHE_MAX = 300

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
        "场景设定图：{name}。3×3 九宫格，同一场景的 9 个机位，逐格不同机位、不重复视角："
        "室内/室外全景、入口门框、主体陈设特写、人物常站位置、光源方向、地面与墙面材质、"
        "招牌与价目、空间纵深、俯视全貌。空镜无人物，空间布局与陈设清楚可辨，景深层次分明。"
        "已知描述：{desc}"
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
    root = skill_dir()
    if not root.exists():
        return ""
    parts: list[str] = []
    limit = 2000 if kind == "scene" else MAX_SECTION_CHARS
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
    body = _FALLBACK.get(kind, _FALLBACK["character"]).format(
        name=name, desc=(desc or "").strip() or "（未提供，按角色定位合理补全）"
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

    key = f"{kind}|{name}|{desc.strip()}|{ratio}"
    hit = _CACHE.get(key)
    if hit is not None:
        return hit[0], hit[1], ""

    brief = build_brief(kind)
    if not brief:
        return fallback_prompt(kind, name, desc, ratio), "skill-skeleton", "技能模板没读到"

    system = (
        f"你在执行技能 `{SKILL_NAME}` 的 Step 4「按模板生成提示词」。\n\n"
        f"# 模板原文\n{brief}\n\n"
        "# 执行要求\n"
        "1. 严格照模板的**结构、段落顺序与措辞**写，不要增删字段、不要改版式、不要另立风格标准；\n"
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
        _CACHE[key] = (text, f"skill:{SKILL_NAME}")
        return text, f"skill:{SKILL_NAME}", ""
    except Exception as exc:  # noqa: BLE001 - 提示词生成失败不能挡住出图
        log.warning("设定图提示词：生成失败，走内置模板（%s）", exc)
        return fallback_prompt(kind, name, desc, ratio), "skill-skeleton", str(exc) or "生成失败"
