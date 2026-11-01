"""渐进式披露：把技能装进上下文，但绝不整份塞进去。

`short-drama-director` 的 SKILL.md 有 169 KB 正文 + 48 份 references。
全量注入 system prompt 必然炸上下文（约 5.5 万 token），而且其中 90% 与当前
这一步无关。所以按四层给：

- L0 平台骨架：角色、硬规则、工具约定 —— 固定且短
- L1 技能索引：每个技能一行（名字 + 版本 + 一句话用途）—— 让 Agent 知道"有什么"
- L2 技能地图：SKILL.md 的章节大纲（不是正文！）+ 参考文件清单 —— 让 Agent 知道"在哪"
- L3 按需自取：`read_skill_file` / `search_skill` 工具 —— 真正需要时才读

核心取舍：**L2 给地图，不给正文。** 一份 170 KB 的技能，
大纲只有 30 行，却足以让模型判断该翻哪一章。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.config import settings

# 标题行：h1~h3，允许 `## 一、xxx` / `## 1. xxx` 这类编号
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$", re.M)

# 索引里每个技能的描述截断长度。60 token ≈ 60~90 字符中文
INDEX_DESC_CHARS = 90
# L2 里 description 的截断长度
MAP_DESC_CHARS = 700
# 大纲最多列多少条标题
MAX_OUTLINE = 40
MIN_SKILL_BUDGET = 2200
MAX_SKILL_BUDGET = 9000


@dataclass(slots=True)
class Section:
    level: int
    title: str
    start: int  # 在正文中的字符偏移
    end: int
    chars: int

    def to_dict(self) -> dict[str, Any]:
        return {"level": self.level, "title": self.title, "chars": self.chars}


@dataclass(slots=True)
class SkillBundle:
    """一个已装技能在磁盘与 DB 里的全部信息。"""

    name: str
    version: str
    display_name: str
    description: str
    root: str  # 绝对路径
    body: str = ""
    outline: list[Section] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)
    priority: int = 100


def build_outline(body: str) -> list[Section]:
    """把正文切成章节区间。`end` 取下一个同级或更高级标题的位置。"""
    heads: list[tuple[int, str, int]] = []
    for m in _HEADING_RE.finditer(body):
        heads.append((len(m.group(1)), m.group(2).strip(), m.start()))

    out: list[Section] = []
    for i, (level, title, start) in enumerate(heads):
        end = len(body)
        for j in range(i + 1, len(heads)):
            if heads[j][0] <= level:
                end = heads[j][2]
                break
        out.append(Section(level=level, title=title, start=start, end=end, chars=end - start))
    return out


def extract_section(body: str, outline: list[Section], section: str) -> tuple[str, str] | None:
    """按标题（精确或包含）取一章。返回 (标题, 正文片段)。"""
    key = section.strip()
    if not key:
        return None
    low = key.lower()
    exact = [s for s in outline if s.title == key]
    fuzzy = [s for s in outline if low in s.title.lower()]
    hit = (exact or fuzzy or [None])[0]
    if hit is None:
        return None
    return hit.title, body[hit.start : hit.end].strip()


def _truncate(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def l0_skeleton(project: dict[str, Any], tool_names: list[str]) -> str:
    """平台骨架。固定文本，不放技能内容。"""
    locks = project.get("locks") or {}
    lock_bits = "、".join(f"{k}={v}" for k, v in locks.items() if v) or "未锁"
    canvas_enabled = "apply_canvas_ops" in tool_names
    # 单独拼，避免在 f-string 里嵌多行字符串（老版本解析器容易栽在这里）
    canvas_block = ""
    if canvas_enabled:
        canvas_block = "\n".join(
            [
                "## 画布（节点工作流）",
                "- 画布是「剧本 → 分镜图 → 视频」的可视化编排。用户说「搭个流程 / 铺一条链 / 加个节点 / 改参数」时，",
                "  **用 apply_canvas_ops 真的把节点建出来**，不要只在对话里描述方案。",
                "- 先 get_canvas 看现状（拿节点 id 与 revision），再一次性提交 ops。一条链 = 同一批里",
                "  add_node × N + connect × (N-1)，不要一个节点一次调用。",
                "- 坐标不用算：add_node 不传 x/y 会自动排到右边一列；传 after=上一个节点 id 就贴在它右侧。",
                "- 节点参数：text{title,content}、image{prompt,model,aspect_ratio}、",
                "  video{prompt,model,resolution,ratio,duration}。素材节点只能用已有 asset_id，禁止编造。",
                "- 画布只搭骨架，正文/提示词要写实：剧本片段、镜头描述具体到能出图，不要写「待补充」。",
                "- **写剧本时一并给 cast 和 props**：produce_episode / upsert_episode 的 episode 里带上",
                "  cast[{name,role,desc}] 与 props[{name,desc,scene_no}]，画布会自动为每个角色/场景/道具",
                "  铺出参考图节点。只写角色名字的话，那些节点只能用通用模板，出图基本不可用。",
                "  desc 写具体的年龄/发型/衣色/疤痕/材质，不要写「英俊」「古朴」这种空话。",
                "",
            ]
        )
    return f"""你是「漫剧工坊」的内置导演 Agent，为项目《{project.get("name", "")}》工作。

## 工作对象
- 项目 ID：`{project.get("id", "")}`
- 状态：{project.get("status", "")}（locked = 七道前置锁已冻结）
- 目标成片时长：{project.get("target_duration_s", 0)} 秒
- 已锁：{lock_bits}

## 硬规则
1. **不要替用户做锁的决定**。七道锁（赛道/素材来源/模型版本/画幅/交付形态/段缝衔接/画风）缺失时，
   停下来把选项摆出来问，禁止默认、禁止推断。
2. 结构化的东西要写进平台，不要只在对话里描述。剧本用 upsert_episode 落库，
   分镜用 upsert_segment 落库，出图用 run_image，出视频用 run_video。
3. 机位的三个字段只能取枚举值，调用 get_camera_enums 确认。非法组合会被平台拒绝，
   错误里会带合法取值，照它改。
4. 批量写入优于逐条写入：一整集/一整段一次提交，不要一个节拍一次调用。
5. 写之前先读。改分镜前先 list_segments 拿 shot_id；改剧本前先 get_episode 拿 beat_no。
6. 不确定就查技能。技能有地图，先看地图再决定读哪一章，不要凭印象编规则。
7. **说「删掉了」之前必须真的调过工具**。清空分集大纲用 clear_outline，删整集（含正文）用
   delete_episodes。工具列表就在下面，不要凭印象说「平台没有删除接口、只能覆盖」——
   那是错的，用户会照着你的话以为做不到。
8. **正文要够长**：每集按项目目标时长写（90 秒 ≈ 330~380 字台词、10~14 个节拍、3~5 场）。
   工具返回的 warnings 说「比目标短太多」就必须补写再落一次，不要说「已控制在目标内」糊弄过去。
9. 出角色 / 场景 / 道具设定图，**先调 build_subject_prompt** 拿提示词（按 sd-asset-engine 模板展开：
   角色四格资产板 + 身份外观三件套 + 反漂移清单、场景九宫格机位、道具四格多角度），
   再把 prompt 和 target_id 原样交给 run_image（target_kind='subject'）。
   不要自己手写设定图提示词 —— 会丢掉版式和禁止项，出图必然漂移；也不要改写它返回的 prompt。

{canvas_block}## 可用工具
{", ".join(tool_names)}

## 回复风格
中文，直接给结论和动作，不复述规则。做完一件事用一两句话说明落到了哪里
（第几集第几场、几个节拍、几段几镜、画布上加了几个节点），不要贴大段 JSON。"""


def l1_index(bundles: list[SkillBundle]) -> str:
    """技能索引：每个技能一行。让模型知道有什么，也知道该不该往下翻。"""
    if not bundles:
        return ""
    lines = ["## 已装技能（地图在下一节，正文用 read_skill_file 按需读）"]
    for b in bundles:
        extra = []
        if b.references:
            extra.append(f"{len(b.references)} 份参考")
        if b.scripts:
            extra.append(f"{len(b.scripts)} 个脚本")
        tail = f"（{'、'.join(extra)}）" if extra else ""
        lines.append(
            f"- `{b.name}` v{b.version} — {_truncate(b.description, INDEX_DESC_CHARS)}{tail}"
        )
    return "\n".join(lines)


def l2_map(bundle: SkillBundle, budget: int) -> str:
    """技能地图：描述 + 章节大纲 + 参考清单。**不含正文。**"""
    parts = [f"### `{bundle.name}` v{bundle.version} · {bundle.display_name}"]
    if bundle.description:
        parts.append(_truncate(bundle.description, MAP_DESC_CHARS))

    if bundle.outline:
        parts.append("章节（用 read_skill_file(skill, section='标题') 读具体章节）：")
        shown = bundle.outline[:MAX_OUTLINE]
        for s in shown:
            indent = "  " * max(0, s.level - 1)
            parts.append(f"{indent}- {s.title} · {s.chars} 字")
        if len(bundle.outline) > len(shown):
            parts.append(f"  …另有 {len(bundle.outline) - len(shown)} 个章节，见 search_skill")

    if bundle.references:
        refs = bundle.references[:24]
        parts.append("参考文件（read_skill_file(skill, path=...) 读）：" + "、".join(refs))
        if len(bundle.references) > len(refs):
            parts.append(f"…另有 {len(bundle.references) - len(refs)} 份，用 search_skill 检索")

    text = "\n".join(parts)
    if len(text) > budget:
        # 大纲按条截断，不截半句
        lines = text.splitlines()
        out: list[str] = []
        used = 0
        for line in lines:
            if used + len(line) + 1 > budget:
                out.append("…（技能地图已按预算截断，用 search_skill 定位）")
                break
            out.append(line)
            used += len(line) + 1
        text = "\n".join(out)
    return text


def assemble(
    project: dict[str, Any],
    bundles: list[SkillBundle],
    tool_names: list[str],
    *,
    char_budget: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """装配 system prompt。返回 (文本, 用量统计)。

    预算分配：L0 固定 → L1 索引 → 剩余给 L2，按技能数平摊。
    技能按 priority 升序，排前面的拿更多预算（总控排最前）。
    """
    budget = char_budget or settings.agent_context_char_budget
    l0 = l0_skeleton(project, tool_names)
    l1 = l1_index(bundles)

    used = len(l0) + len(l1) + 200  # 200 留给拼装标题
    remain = max(0, budget - used)

    ordered = sorted(bundles, key=lambda b: (b.priority, b.name))
    per = 0
    if ordered:
        per = max(MIN_SKILL_BUDGET, min(MAX_SKILL_BUDGET, remain // len(ordered)))

    sections: list[str] = []
    detail: list[dict[str, Any]] = []
    for b in ordered:
        # 预算不够时缩到 1200，再不够就只留标题
        cap = min(per, remain)
        if cap < 400:
            sections.append(f"### `{b.name}` v{b.version}（预算不足，仅登记）")
            detail.append({"name": b.name, "chars": 0, "truncated": True})
            continue
        block = l2_map(b, cap)
        sections.append(block)
        detail.append({"name": b.name, "chars": len(block), "truncated": len(block) >= cap})
        remain -= len(block)

    pieces = [l0]
    if l1:
        pieces.append(l1)
    if sections:
        pieces.append("## 技能地图\n\n" + "\n\n".join(sections))
    text = "\n\n".join(pieces)

    stats = {
        "chars": len(text),
        "budget": budget,
        "l0_chars": len(l0),
        "l1_chars": len(l1),
        "l2_chars": len(text) - len(l0) - len(l1) - 30,
        "skills": detail,
        "est_tokens": len(text) // 2,  # 中文约 2 字符/token 的保守估计
    }
    return text, stats
