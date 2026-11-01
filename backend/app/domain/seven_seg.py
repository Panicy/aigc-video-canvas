"""七段式投喂稿：编译器 + 反解析器 + 字数门禁。

权威：short-drama-director/references/model-adapters.md §5

唯一命名「七段式」，禁写「八段式/六栏/九栏」：
  段1【画幅风格】→ 段2【场景资产】→ 段3【核心人物】→ 段4【站位声明】
  → 段5【时间轴分镜】→ 段6【音效】→ 段7【强制禁止项】
  ＋ 段8【STYLE｜视觉风格·全片锁死】＋ 段9【PERFORMANCE】 ← 仅选定导演卡时才有

镜行只写三要素（不写「跟随@谁」）：
  [镜头N] 景别 · 视角角度 · 运镜。动作描述。声音：…。台词：…
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.domain.camera_rules import CAMERA_MOVE, CAMERA_VIEW, SHOT_SIZE

# ============ 字数门禁（以 gate_check.py 实装值为准） ============

PROMPT_LIMITS: dict[str, dict[str, Any]] = {
    "seedance-2.5": {"soft": 2600, "hard": 3000, "unit": "字"},
    "seedance-2.0": {"soft": 1900, "hard": 2000, "unit": "字"},
    # 7000 是 CompShare API「所有 text 合并」的硬限，不是目标值
    "minimax-h3": {"soft": 3500, "hard": 7000, "unit": "字符"},
}
FILE_HARD_LIMIT = 4500  # C4 篇级兜底

# 七段式字数预算占比（编译时按硬上限分配）
SECTION_BUDGET = [
    ("段1", "画幅风格", 0.05),
    ("段2", "场景资产", 0.08),
    ("段3", "核心人物", 0.10),
    ("段4", "站位声明", 0.12),
    ("段5", "时间轴分镜", 0.50),
    ("段6", "音效", 0.05),
    ("段7", "强制禁止项", 0.03),
]

# 段7 默认只写四项（2026-10-13 修订：禁加长清单，被禁词根就是画面词）
DEFAULT_BAN = "画面：禁字幕、禁水印（含 Logo）；音频：禁背景音乐、禁旁白"

SECTION_TITLES = {
    "画幅风格": "段1",
    "场景资产": "段2",
    "核心人物": "段3",
    "站位声明": "段4",
    "时间轴分镜": "段5",
    "音效": "段6",
    "强制禁止项": "段7",
    "STYLE｜视觉风格 · 全片锁死": "段8",
    "PERFORMANCE｜表演与动作 · 全片锁死": "段9",
}

ASPECT_LABEL = {"16:9": "16:9 横屏", "9:16": "9:16 竖屏", "21:9": "21:9 宽幕"}


@dataclass
class CompiledSection:
    code: str
    title: str
    text: str
    chars: int
    quota: int


@dataclass
class CompileResult:
    text: str
    chars: int
    unit: str
    soft: int
    hard: int
    sections: list[CompiledSection] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "chars": self.chars,
            "unit": self.unit,
            "budget": {"soft": self.soft, "hard": self.hard, "file_hard": FILE_HARD_LIMIT},
            "sections": [
                {
                    "code": s.code,
                    "title": s.title,
                    "chars": s.chars,
                    "quota": s.quota,
                    "over": s.chars > s.quota,
                }
                for s in self.sections
            ],
            "issues": self.issues,
        }


def _shot_line(shot: Any) -> str:
    """镜行三要素 + 动作 + 声音 + 台词。禁写「跟随@谁」。"""
    def g(name: str, default: str = "") -> str:
        v = shot.get(name) if isinstance(shot, dict) else getattr(shot, name, default)
        return str(v if v is not None else default).strip()

    no = shot.get("shot_no") if isinstance(shot, dict) else getattr(shot, "shot_no", 0)
    head = f"[镜头{no}] {g('shot_size')} · {g('camera_view')} · {g('camera_move')}。"

    parts = [head]
    action = g("action")
    if action:
        parts.append(action if action.endswith(("。", "！", "？")) else action + "。")

    expression = g("expression")
    if expression:
        parts.append(f"表演：{expression if expression.endswith('。') else expression + '。'}")

    state_before, state_after = g("state_before"), g("state_after")
    if state_before and state_after:
        parts.append(f"状态：{state_before}→{state_after}。")

    sound = g("sound")
    if sound:
        parts.append(f"声音：{sound if sound.endswith('。') else sound + '。'}")

    dialogue = g("dialogue")
    if dialogue:
        speaker = g("anchor_character")
        tone = g("tone")
        who = speaker or "角色"
        lead = f"{who}（{tone}）：" if tone else f"{who}："
        parts.append(f"台词：{lead}「{dialogue}」。" if not dialogue.startswith("「") else f"台词：{lead}{dialogue}。")
        emphasis = g("emphasis")
        if emphasis:
            parts.append(f"重音：{emphasis}。")

    light = g("light")
    if light:
        parts.append(f"光影：{light if light.endswith('。') else light + '。'}")

    return "".join(parts)


def compile_segment(
    *,
    segment: Any,
    shots: list[Any],
    locks: dict[str, Any] | None = None,
    scene: Any = None,
    characters: list[dict[str, str]] | None = None,
    scenes_assets: list[dict[str, str]] | None = None,
    blocking: dict[str, Any] | None = None,
    sound_design: str = "",
    style_phrase: str = "",
    model_version: str = "",
    scene_anchor: str = "@SCN-001",
) -> CompileResult:
    """把结构化段编译成七段式文本。

    characters / scenes_assets 元素形如 {"anchor": "@CHR-001", "desc": "林渊：…"}
    blocking 形如 {"coordinate": "…", "positions": ["@林渊：…"], "axis": "…"}
    scene_anchor 是该场的场景锚点码（与设定图 asset.anchor_code 同一个码）。
    """
    locks = locks or {}

    def sg(name: str, default: Any = "") -> Any:
        if isinstance(segment, dict):
            return segment.get(name, default)
        return getattr(segment, name, default)

    model = model_version or str(sg("model") or locks.get("model_version") or "")
    limits = PROMPT_LIMITS.get(model, PROMPT_LIMITS["seedance-2.0"])
    hard = int(limits["hard"])
    unit = str(limits["unit"])

    ratio = str(sg("ratio") or locks.get("aspect_ratio") or "")
    ratio_label = ASPECT_LABEL.get(ratio, ratio)

    # ---- 段1 画幅风格 ----
    s1_bits = [ratio_label] if ratio_label else []
    if style_phrase:
        s1_bits.append(style_phrase[:30])
    if model:
        s1_bits.append(f"model={model}")
    sec1 = " · ".join(s1_bits)

    # ---- 段2 场景资产（@SCN / @PRP 并列） ----
    scene_lines: list[str] = []
    if scene is not None:
        def scg(n: str) -> str:
            v = scene.get(n) if isinstance(scene, dict) else getattr(scene, n, "")
            return str(v or "")

        place = "·".join(x for x in (scg("int_ext"), scg("location"), scg("time_of_day")) if x)
        if place:
            scene_lines.append(f"{scene_anchor} {place}")
    for a in scenes_assets or []:
        anchor = a.get("anchor", "")
        desc = a.get("desc", "")
        if anchor and desc:
            scene_lines.append(f"{anchor} {desc}")
    sec2 = "；".join(scene_lines)

    # ---- 段3 核心人物 ----
    char_lines = []
    for c in characters or []:
        anchor = c.get("anchor", "")
        desc = c.get("desc", "")
        if anchor and desc:
            char_lines.append(f"{anchor} {desc}")
    sec3 = "；".join(char_lines)

    # ---- 段4 站位声明 ----
    blk = blocking or {}
    blk_lines = []
    if blk.get("coordinate"):
        blk_lines.append(f"场景坐标系：{blk['coordinate']}")
    for p in blk.get("positions") or []:
        blk_lines.append(str(p))
    if blk.get("axis"):
        blk_lines.append(f"轴线：{blk['axis']}")
    sec4 = "；".join(blk_lines)

    # ---- 段5 时间轴分镜 ----
    sec5 = "\n".join(_shot_line(s) for s in sorted(
        shots, key=lambda x: (x.get("shot_no") if isinstance(x, dict) else getattr(x, "shot_no", 0))
    ))

    # ---- 段6 音效 ----
    sec6 = sound_design

    # ---- 段7 强制禁止项 ----
    sec7 = DEFAULT_BAN

    raw_sections = [
        ("段1", "画幅风格", sec1),
        ("段2", "场景资产", sec2),
        ("段3", "核心人物", sec3),
        ("段4", "站位声明", sec4),
        ("段5", "时间轴分镜", sec5),
        ("段6", "音效", sec6),
        ("段7", "强制禁止项", sec7),
    ]

    # ---- 段8/段9：仅当画风锁选了具体导演卡 ----
    style_lock = str(locks.get("style_lock") or "")
    if style_lock and style_lock not in ("recommend", "custom"):
        raw_sections.append(("段8", "STYLE｜视觉风格 · 全片锁死", str(locks.get("style_params") or "")))
        if locks.get("performance_params"):
            raw_sections.append(
                ("段9", "PERFORMANCE｜表演与动作 · 全片锁死", str(locks["performance_params"]))
            )

    quota_map = {code: int(hard * pct) for code, _, pct in SECTION_BUDGET}
    sections: list[CompiledSection] = []
    blocks: list[str] = []
    for code, title, text in raw_sections:
        if not text and code in ("段2", "段3", "段4", "段6"):
            continue  # 空栏不进稿，避免模型读空
        block = f"【{title}】{text}" if text else f"【{title}】"
        blocks.append(block)
        sections.append(
            CompiledSection(
                code=code,
                title=title,
                text=text,
                chars=len(block),
                quota=quota_map.get(code, 0),
            )
        )

    full_text = "\n".join(blocks)
    total = len(full_text)

    # ---- 字数门禁 ----
    issues: list[dict[str, Any]] = []
    if total > hard:
        issues.append(
            {
                "rule": "M7",
                "severity": "fail",
                "message": f"提示词 {total} {unit}，超过 {model or '该模型'} 硬上限 {hard}",
                "hint": "先砍段5 程度副词 → 标注次级人物出画 → 压资产描述 → 最后才拆段",
            }
        )
    elif total > int(limits["soft"]):
        issues.append(
            {
                "rule": "M8",
                "severity": "warn",
                "message": f"提示词 {total} {unit}，落在软上限区间（> {limits['soft']}）",
                "hint": "建议压一轮，太长会稀释关键信息",
            }
        )
    if total > FILE_HARD_LIMIT:
        issues.append(
            {
                "rule": "C4",
                "severity": "warn",
                "message": f"单文件 {total} 字符，超过篇级兜底 {FILE_HARD_LIMIT}",
                "hint": "篇级兜底按整份文件计，多段稿按段判",
            }
        )
    for s in sections:
        if s.quota and s.chars > s.quota * 1.3:
            issues.append(
                {
                    "rule": "M8b",
                    "severity": "info",
                    "message": f"{s.code}【{s.title}】{s.chars} {unit}，超出该栏预算 {s.quota} 的 30%",
                    "hint": "栏位失衡会挤占段5 的动作描述空间",
                }
            )

    return CompileResult(
        text=full_text,
        chars=total,
        unit=unit,
        soft=int(limits["soft"]),
        hard=hard,
        sections=sections,
        issues=issues,
    )


# ============ 反解析 ============

_SECTION_RE = re.compile(r"【([^】]+)】")
_SHOT_RE = re.compile(
    r"\[镜头\s*(\d+)\]\s*"
    r"(?P<size>[^·。]+?)\s*·\s*(?P<view>[^·。]+?)\s*·\s*(?P<move>[^。]+?)\s*[。]"
    r"(?P<rest>.*)$"
)


@dataclass
class ParsedShot:
    shot_no: int
    shot_size: str
    camera_view: str
    camera_move: str
    action: str = ""
    sound: str = ""
    dialogue: str = ""
    light: str = ""


def _nearest(value: str, pool: list[str]) -> str:
    """容错归一：完全命中优先，其次包含关系，最后返回原值。"""
    v = value.strip()
    if v in pool:
        return v
    for p in pool:
        if p in v or v in p:
            return p
    return v


def parse_seven_seg(text: str) -> dict[str, Any]:
    """把七段式文本反解成结构化。容错优先，不追求 100% 精确。"""
    sections: dict[str, str] = {}
    matches = list(_SECTION_RE.finditer(text))
    for i, m in enumerate(matches):
        title = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections[title] = text[start:end].strip()

    shots: list[ParsedShot] = []
    timeline = sections.get("时间轴分镜", "")
    for line in timeline.splitlines():
        line = line.strip()
        if not line.startswith("[镜头"):
            continue
        m = _SHOT_RE.match(line)
        if not m:
            continue
        rest = m.group("rest") or ""
        sound = ""
        dialogue = ""
        light = ""

        sm = re.search(r"声音：(.+?)(?:。|$)", rest)
        if sm:
            sound = sm.group(1).strip()

        dm = re.search(r"台词：(.+?)(?:。|$)", rest)
        if dm:
            dialogue = dm.group(1).strip()

        lm = re.search(r"光影：(.+?)(?:。|$)", rest)
        if lm:
            light = lm.group(1).strip()

        action = re.split(r"声音：|台词：|光影：", rest)[0].strip().rstrip("。")

        shots.append(
            ParsedShot(
                shot_no=int(m.group(1)),
                shot_size=_nearest(m.group("size"), SHOT_SIZE),
                camera_view=_nearest(m.group("view"), CAMERA_VIEW),
                camera_move=_nearest(m.group("move"), CAMERA_MOVE),
                action=action,
                sound=sound,
                dialogue=dialogue,
                light=light,
            )
        )

    return {
        "sections": sections,
        "shots": [s.__dict__ for s in shots],
        "has_ban_block": bool(sections.get("强制禁止项")),
        "section_order": [m.group(1).strip() for m in matches],
    }


def check_shape(text: str) -> list[dict[str, Any]]:
    """C7：七段式缺栏检查。"""
    found = {m.group(1).strip() for m in _SECTION_RE.finditer(text)}
    required = [t for t in SECTION_TITLES if SECTION_TITLES[t] in ("段1", "段5", "段7")]
    missing = [t for t in required if t not in found]
    issues: list[dict[str, Any]] = []
    if missing:
        issues.append(
            {
                "rule": "C7",
                "severity": "fail",
                "message": f"七段式缺栏：{', '.join(missing)}",
                "hint": "段1/段5/段7 是硬性必填栏位",
            }
        )
    return issues
