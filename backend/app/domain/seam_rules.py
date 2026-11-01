"""段缝衔接质检（S 规则）· D 锁落地。

权威来源：short-drama-director `references/segment-splicing.md`（段缝衔接唯一权威）。

核心机制 —— **尾帧锚定法** 三步：
    ① 段末冻结：末镜「0.5 秒收束窗 + 末 1 秒整秒硬定格」
    ② 截图复用：上一段真实末帧 → 下一段的画面依据（首帧或参考图）
    ③ 0 级同档景别承接：上一段末帧档位 = 下一段首帧档位

为什么必须 0 级（而非"相邻档"就够）：尾帧截图就是下段首帧参考图，
档位对不上 → "挂了等于没挂"（用户原话：「我拿来参考个毛线呀」）。

本模块负责：
    S1 末镜景别必须装下全员（禁大远景/远景）——可截性前提
    S2 段缝景别落差（做了收束动作 → 必须 0 级；未做收束 → ≤1 级，≥2 级须有过渡手段）
    S3 段缝人物进出场律（后段新增具名人物须有入画/先声/空镜/末镜句尾交代之一）
    S4 末镜末 1 秒定格 + 末台词静默预算（定格期禁台词）
    S5 末镜背景锚点可见（禁特写/大特写 —— 背景锚点装不进画面）
    S6 跨段背景锚点一致性（未移动人物的背景锚点不得换位/消失/增生/翻转/改比例）

另提供 D 锁四模式的行为差异（见 `splice_mode`）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from app.domain.camera_rules import Issue

Severity = Literal["fail", "warn", "info"]

# ============ 景别阶梯（9 级 · 由宽到紧） ============
# 系统枚举只有 7 档，这里给出与 short-drama-director 阶梯的映射。
# 顺序 = 由宽到紧，落差级数 = 两个索引之差的绝对值。
SIZE_LADDER: list[str] = [
    "极宏观大远景EWS",
    "远景",
    "全景",
    "中全景",
    "中景",
    "中近景",
    "近景",
    "特写",
    "大特写",
]

# 系统的 shot_size 枚举 → 阶梯位置。未知值按「中景」兜底。
_SIZE_ALIAS: dict[str, str] = {
    "极宏观大远景EWS": "极宏观大远景EWS",
    "大远景": "极宏观大远景EWS",
    "远景": "远景",
    "全景": "全景",
    "中全景": "中全景",
    "中景": "中景",
    "中近景": "中近景",
    "近景": "近景",
    "特写": "特写",
    "大特写": "大特写",
    "极微距特写ECU": "大特写",
}

# 末镜禁用的档位（人物过小、脸不可辨 → 下一段拿不到脸部信息）
LAST_SHOT_BANNED = {"极宏观大远景EWS", "远景"}

# ============ 收束动作识别 ============
# 末镜写了「后拉/拉远/推开…至 {景别}」→ 有明确落档 → 下一段必须同档（0 级）
_CONVERGE_VERBS = ("后拉", "拉远", "拉开", "拉出", "退至", "退到", "推近至", "推至", "收到")
# 有收束动词但没写落档景别 → 视为「做了收束但档位不明」，按起始档算（宽容 1 级）
_TO_PHRASE = re.compile(r"(?:后拉|拉远|拉开|拉出|退至|退到|推近至|推至|收到)[^，。；]{0,8}?(全景|中全景|中景|中近景|近景|特写|大特写|远景|大远景)")

# ============ 过渡手段（豁免跳档的唯一路径）============
_TRANSITION_TOKENS = (
    "遮挡", "甩镜", "运动模糊", "叠化", "黑场", "淡出", "淡入",
    "转场", "闪白", "前景遮挡", "形状匹配", "相似动作",
)

# ============ 段缝人物进出场（§四·补二）============
_ENTER_TOKENS = (
    "入画", "走进", "进门", "跨门槛", "推门", "从外", "从里屋", "从走廊",
    "声先入", "传来", "空镜", "转场", "画外", "走入", "跨进", "推门而入",
)


def size_rank(shot_size: str) -> int:
    """景别在阶梯上的位置（越大越紧）。未知景别按「中景」处理。"""
    canon = _SIZE_ALIAS.get(str(shot_size or "").strip(), "中景")
    try:
        return SIZE_LADDER.index(canon)
    except ValueError:
        return SIZE_LADDER.index("中景")


def size_gap(a: str, b: str) -> int:
    """两档景别之间的落差级数（0 = 同档）。"""
    return abs(size_rank(a) - size_rank(b))


def has_transition(text: str) -> bool:
    t = str(text or "")
    return any(tok in t for tok in _TRANSITION_TOKENS)


def has_enter_transition(text: str) -> bool:
    t = str(text or "")
    return any(tok in t for tok in _ENTER_TOKENS)


def converge_target(shot_size: str, action: str) -> tuple[str, bool]:
    """末镜的收束终点档。

    返回 (终点景别, 是否明确落档)。
    镜行写了「后拉…至全景」→ ("全景", True)；
    只写了「后拉」没写落哪档 → (起始档, False)。
    """
    m = _TO_PHRASE.search(str(action or ""))
    if m:
        return m.group(1), True
    return str(shot_size or ""), False


@dataclass
class SegmentShotView:
    """段内镜头最小视图。"""

    shot_no: int
    shot_size: str
    camera_view: str
    camera_move: str
    duration_s: float
    action: str = ""
    dialogue: str = ""
    anchor_character: str = ""


@dataclass
class SeamView:
    """段缝最小视图：相邻两段。"""

    prev_segment_no: int
    prev_last_shot: SegmentShotView | None
    prev_characters: list[str] = field(default_factory=list)
    next_segment_no: int = 0
    next_first_shot: SegmentShotView | None = None
    next_characters: list[str] = field(default_factory=list)
    splice_mode: str = "hard_cut"
    # 背景锚点（人名 → 身后背景物描述）。按段提供，用于 S5/S6 检查。
    prev_bg_anchors: dict[str, str] = field(default_factory=dict)
    next_bg_anchors: dict[str, str] = field(default_factory=dict)
    # 末镜行文本（含编译期追加的锚点锁定后缀），S5/S6 据此判断锚点是否写进末镜
    prev_last_shot_action: str = ""


# ============ S1 · 末镜景别可截性 ============


def check_last_shot_framing(seam: SeamView) -> list[Issue]:
    """S1：末镜须装下全员 —— 禁大远景/远景。

    末帧要当下一段首帧参考图，人物过小 → 拿不到脸部信息 → 直接伤「主角脸一致」这条命门。
    """
    issues: list[Issue] = []
    last = seam.prev_last_shot
    if last is None:
        return issues
    canon = _SIZE_ALIAS.get(last.shot_size.strip(), "")
    if canon in LAST_SHOT_BANNED:
        issues.append(
            Issue(
                rule="S1",
                severity="fail",
                message=(
                    f"段{seam.prev_segment_no} 末镜景别「{last.shot_size}」不可作尾帧参考"
                    f"（人物过小、脸不可辨）"
                ),
                target="segment",
                ref={
                    "segment_no": seam.prev_segment_no,
                    "shot_no": last.shot_no,
                    "shot_size": last.shot_size,
                },
                hint="末镜须用中全景/中景装下本段全部在场人物，最远不得超出全景",
            )
        )
    return issues


# ============ S2 · 段缝景别落差 ============


def check_seam_size_gap(seam: SeamView) -> list[Issue]:
    """S2：末镜终点档 → 首镜起点档的落差。

    做了收束动作（写了落档景别）→ 必须 0 级同档（反向收紧 ≥1 级即不合格）；
    未做收束 → 容忍 1 级（相邻档），≥2 级即跳切，除非镜行内写出过渡手段。
    """
    issues: list[Issue] = []
    last = seam.prev_last_shot
    first = seam.next_first_shot
    if last is None or first is None:
        return issues

    end_size, explicit = converge_target(last.shot_size, last.action)
    gap = size_gap(end_size, first.shot_size)

    transition = has_transition(last.action) or has_transition(first.action)

    if explicit:
        # 有明确收束落档 → 必须 0 级（技能原文：反向收紧 ≥1 级即不合格，是实测病征）
        if gap > 0 and not transition:
            issues.append(
                Issue(
                    rule="S2",
                    severity="fail",
                    message=(
                        f"段缝 {seam.prev_segment_no}→{seam.next_segment_no}："
                        f"末镜收束到「{end_size}」，首镜却起「{first.shot_size}」，"
                        f"反向收紧 {gap} 级"
                    ),
                    target="segment",
                    ref={
                        "prev_segment_no": seam.prev_segment_no,
                        "next_segment_no": seam.next_segment_no,
                        "end_size": end_size,
                        "start_size": first.shot_size,
                        "gap": gap,
                        "explicit": True,
                    },
                    hint=(
                        f"尾帧截图就是下段首帧参考图，必须同档（0 级）——"
                        f"下一段首镜改成「{end_size}」起手，段内再自由推回"
                        f"；或写出可见的过渡手段（遮挡/甩镜/叠化/黑场）"
                    ),
                )
            )
        return issues

    # 未做明确收束 → 容忍 1 级
    if gap >= 2 and not transition:
        issues.append(
            Issue(
                rule="S2",
                severity="warn",
                message=(
                    f"段缝 {seam.prev_segment_no}→{seam.next_segment_no}："
                    f"末镜「{last.shot_size}」→ 首镜「{first.shot_size}」落差 {gap} 级（跳切）"
                ),
                target="segment",
                ref={
                    "prev_segment_no": seam.prev_segment_no,
                    "next_segment_no": seam.next_segment_no,
                    "gap": gap,
                },
                hint="要么把末镜/首镜调到相邻档（≤1 级），要么在镜行里写出可见的过渡手段（遮挡/甩镜/叠化/黑场）",
            )
        )
    return issues


# ============ S3 · 段缝人物进出场律 ============


def check_seam_cast_continuity(seam: SeamView) -> list[Issue]:
    """S3：后段新增的具名人物必须有进出场交代。

    病根：段1 场上两人 → 段2 开场四人围桌，另两人凭空出现 → 观众读作「跳了一段」。
    """
    issues: list[Issue] = []
    prev_set = {c.strip() for c in seam.prev_characters if c.strip()}
    next_set = {c.strip() for c in seam.next_characters if c.strip()}
    newcomers = sorted(next_set - prev_set)
    if not newcomers:
        return issues

    # 过渡交代可以写在本段首镜行，也可以写在上段末镜行句尾
    tail_text = f"{seam.prev_last_shot.action if seam.prev_last_shot else ''} {seam.prev_last_shot.dialogue if seam.prev_last_shot else ''}"
    head_text = f"{seam.next_first_shot.action if seam.next_first_shot else ''} {seam.next_first_shot.dialogue if seam.next_first_shot else ''}"

    missing = [n for n in newcomers if not has_enter_transition(tail_text) and not has_enter_transition(head_text)]
    if missing:
        issues.append(
            Issue(
                rule="S3",
                severity="warn",
                message=(
                    f"段缝 {seam.prev_segment_no}→{seam.next_segment_no}："
                    f"新增具名人物 {'、'.join(missing)} 凭空出现，没有进出场交代"
                ),
                target="segment",
                ref={
                    "prev_segment_no": seam.prev_segment_no,
                    "next_segment_no": seam.next_segment_no,
                    "newcomers": missing,
                },
                hint=(
                    "四选一：① 画内入画（自画面外走入画框，带方向）"
                    "② 画外先声（声先入，下一镜才入画）"
                    "③ 空镜转场层 ④ 上段末镜行句尾一句过渡"
                ),
            )
        )
    return issues


# ============ S4 · 末镜定格与台词静默预算 ============

# 语速档（字/秒）：快速 11~12，常速 8~9
_DIALOGUE_RATE = 9.0
# 标点停顿折算（秒）
_PUNCT_PAUSE = 0.3


def check_last_shot_freeze(seam: SeamView, *, splice_mode: str = "") -> list[Issue]:
    """S4：末 1 秒硬定格区禁台词；定格指令本身要写进末镜。

    只在 D 锁①「末帧定格承接」时强制 —— 其他模式段末不需要定格帧。
    """
    issues: list[Issue] = []
    if splice_mode and splice_mode != "last_frame_hold":
        return issues

    last = seam.prev_last_shot
    if last is None:
        return issues

    # 末 1 秒是硬定格区 → 可说话时长 = 镜长 − 1
    speakable = max(0.0, float(last.duration_s or 0) - 1.0 - _PUNCT_PAUSE)
    budget = int(speakable * _DIALOGUE_RATE)
    dialogue = str(last.dialogue or "").strip()
    chars = len([c for c in dialogue if not c.isspace()])

    if chars > budget:
        issues.append(
            Issue(
                rule="S4",
                severity="warn",
                message=(
                    f"段{seam.prev_segment_no} 末镜定格期被台词占用："
                    f"末 1 秒是硬定格区，{last.duration_s:g}s 镜实际只有 {speakable:.1f}s 能说话，"
                    f"约 {budget} 字，当前 {chars} 字"
                ),
                target="segment",
                ref={
                    "segment_no": seam.prev_segment_no,
                    "shot_no": last.shot_no,
                    "budget": budget,
                    "chars": chars,
                },
                hint=(
                    "三选一：① 台词前移到更早的镜 ② 加长末镜（每加 1s 买回约 6 字）"
                    "③ 末镜改无台词镜（纯收束 + 定格，最稳）"
                ),
            )
        )

    # 定格指令缺失
    text = f"{last.action} {last.dialogue}"
    if "定格" not in text and "静止" not in text and "冻结" not in text:
        issues.append(
            Issue(
                rule="S4b",
                severity="info",
                message=(
                    f"段{seam.prev_segment_no} 末镜没写定格指令 —— "
                    f"尾帧锚定需要末 1 秒整秒硬定格才能截出稳定帧"
                ),
                target="segment",
                ref={"segment_no": seam.prev_segment_no, "shot_no": last.shot_no},
                hint="末镜行写「末 1 秒全体人物保持当前姿态与站位、动作完全静止、画面定格」，并在其前 0.5 秒做运动收束",
            )
        )
    return issues


# ============ S5 · 末镜背景锚点可见 ============

# 这些档位装不下背景锚点（人物太近、背景被虚化/裁掉）→ 锚点不可辨
_BG_ANCHOR_TOO_TIGHT = {"特写", "大特写"}
# 末镜行里写「背景锚点」这个词根 → 锚点描述已写进末镜
_ANCHOR_LOCK_TOKEN = "背景锚点"


def check_last_shot_bg_anchor(seam: SeamView) -> list[Issue]:
    """S5：末镜须让背景锚点可见 + 锚点锁定写进末镜。

    技能依据（segment-splicing.md §背景锚点锁 / §二 末帧可截性要件③）：
      背景锚点不可辨（过度特写或遮挡）→ 末帧不可用 → 触发兜底处置。
      站位声明每人绑定了背景锚点，末镜行也须把锚点写进画面（防模型渲染时丢失）。
    """
    issues: list[Issue] = []
    last = seam.prev_last_shot
    if last is None:
        return issues
    if not seam.prev_bg_anchors:
        return issues

    canon = _SIZE_ALIAS.get(last.shot_size.strip(), "")
    if canon in _BG_ANCHOR_TOO_TIGHT:
        issues.append(
            Issue(
                rule="S5",
                severity="warn",
                message=(
                    f"段{seam.prev_segment_no} 末镜景别「{last.shot_size}」过紧 —— "
                    f"背景锚点装不进画面（末帧不可用要件③）"
                ),
                target="segment",
                ref={
                    "segment_no": seam.prev_segment_no,
                    "shot_no": last.shot_no,
                    "shot_size": last.shot_size,
                },
                hint="末镜改回全景/中全景/中景，让每名人物的身后背景锚点可辨",
            )
        )

    # 锚点锁定写没写进末镜：检查末镜行文本里有没有「背景锚点」词根
    text = seam.prev_last_shot_action or last.action
    if seam.prev_bg_anchors and _ANCHOR_LOCK_TOKEN not in str(text):
        names = "、".join(list(seam.prev_bg_anchors)[:4])
        issues.append(
            Issue(
                rule="S5b",
                severity="info",
                message=(
                    f"段{seam.prev_segment_no} 末镜行没写背景锚点锁定 —— "
                    f"站位声明绑定了锚点（{names}…），末镜须复述以免渲染时丢失"
                ),
                target="segment",
                ref={"segment_no": seam.prev_segment_no, "shot_no": last.shot_no},
                hint="末镜行追加「背景锚点：{各人身后背景物}，方位与比例不变」",
            )
        )
    return issues


# ============ S6 · 跨段背景锚点一致性 ============


def check_bg_anchor_continuity(seam: SeamView) -> list[Issue]:
    """S6：相邻段未移动人物的背景锚点不得漂移。

    技能依据（C17d 跨段站位漂移 / 背景锚点锁「不变」条）：
      人物未移动、摄影机未移动时，背景锚点不得换位、消失、增生、翻转或改变比例。
    本检查做「背景锚点描述字符串」级比对 —— 词库是稳定画面词，
      换了词根即视为锚点漂移。人物若在本段有移动（S3 已交代入画），跳过。
    """
    issues: list[Issue] = []
    if not seam.prev_bg_anchors or not seam.next_bg_anchors:
        return issues

    prev_names = {c.strip() for c in seam.prev_characters if c.strip()}
    next_names = {c.strip() for c in seam.next_characters if c.strip()}
    # 本段没移动的人 = 两段都在，且没有被 S3 判定为新增（新增者跳过）
    newcomers = next_names - prev_names
    stayed = (prev_names & next_names) - newcomers

    drifted: list[str] = []
    vanished: list[str] = []
    for name in sorted(stayed):
        prev_bg = str(seam.prev_bg_anchors.get(name, "")).strip()
        next_bg = str(seam.next_bg_anchors.get(name, "")).strip()
        if not prev_bg:
            continue
        if not next_bg:
            vanished.append(name)
        elif prev_bg != next_bg:
            drifted.append(f"{name}（{prev_bg}→{next_bg}）")

    if drifted:
        issues.append(
            Issue(
                rule="S6",
                severity="warn",
                message=(
                    f"段缝 {seam.prev_segment_no}→{seam.next_segment_no}："
                    f"未移动人物背景锚点漂移 {len(drifted)} 处：{'、'.join(drifted)}"
                ),
                target="segment",
                ref={
                    "prev_segment_no": seam.prev_segment_no,
                    "next_segment_no": seam.next_segment_no,
                    "drifted": drifted,
                },
                hint=(
                    "人相对背景不动，站位才不会漂 —— 未移动人物的身后背景物须保持一致；"
                    "确实换了位置，就在后段站位声明写明位移（入画/走到…）"
                ),
            )
        )
    if vanished:
        issues.append(
            Issue(
                rule="S6b",
                severity="info",
                message=(
                    f"段缝 {seam.prev_segment_no}→{seam.next_segment_no}："
                    f"未移动人物 {('、'.join(vanished))} 在下段丢了背景锚点绑定"
                ),
                target="segment",
                ref={"prev_segment_no": seam.prev_segment_no, "next_segment_no": seam.next_segment_no, "vanished": vanished},
                hint="下段站位声明给该人物补上身后背景锚点",
            )
        )
    return issues


# ============ 汇总 ============


def check_seam(seam: SeamView) -> list[Issue]:
    """跑全部段缝规则（S1~S6）。"""
    issues: list[Issue] = []
    issues += check_last_shot_framing(seam)
    issues += check_seam_size_gap(seam)
    issues += check_seam_cast_continuity(seam)
    issues += check_last_shot_freeze(seam, splice_mode=seam.splice_mode)
    issues += check_last_shot_bg_anchor(seam)
    issues += check_bg_anchor_continuity(seam)
    return issues


def seam_report(seam: SeamView) -> dict[str, Any]:
    """段缝衔接报告 —— 对应技能里的「相邻段边界推荐表」交付格式。"""
    last = seam.prev_last_shot
    first = seam.next_first_shot
    end_size, explicit = converge_target(last.shot_size, last.action) if last else ("", False)
    start_size = first.shot_size if first else ""
    gap = size_gap(end_size, start_size) if (last and first) else 0
    transition = has_transition(last.action) if last else False
    report = {
        "prev_segment_no": seam.prev_segment_no,
        "next_segment_no": seam.next_segment_no,
        "end_size": end_size,
        "end_size_explicit": explicit,
        "start_size": start_size,
        "gap": gap,
        "gap_ok": gap == 0 or (not explicit and gap <= 1) or transition,
        "gap_required": 0 if explicit else 1,
        "transition": transition,
        "newcomers": sorted(
            {c.strip() for c in seam.next_characters if c.strip()}
            - {c.strip() for c in seam.prev_characters if c.strip()}
        ),
        "splice_mode": seam.splice_mode,
        # 背景锚点（人名 → 身后背景物描述），前端段缝卡直接展示
        "prev_bg_anchors": {k: v for k, v in (seam.prev_bg_anchors or {}).items() if v},
        "next_bg_anchors": {k: v for k, v in (seam.next_bg_anchors or {}).items() if v},
        "bg_anchor_ok": check_bg_anchor_continuity(seam) == [],
        "issues": [i.to_dict() for i in check_seam(seam)],
    }
    return report


__all__ = [
    "SIZE_LADDER",
    "SegmentShotView",
    "SeamView",
    "check_seam",
    "check_seam_cast_continuity",
    "check_seam_size_gap",
    "check_last_shot_framing",
    "check_last_shot_freeze",
    "check_last_shot_bg_anchor",
    "check_bg_anchor_continuity",
    "converge_target",
    "has_enter_transition",
    "has_transition",
    "seam_report",
    "size_gap",
    "size_rank",
]
