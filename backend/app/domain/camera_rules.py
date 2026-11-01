"""机位规则校验器。

权威：short-drama-director/references/camera-specs-15rules.md

「机位」在产品里 = 镜头规格三要素：景别 · 视角角度 · 运镜。
写成枚举才能校验 —— 这是把导演经验变成可机检规则的关键一步。

M1 中景/全景配 90° 侧拍          → FAIL（必须 30°–60° 斜角）
M2 连续两镜同景别 + 同机位        → WARN（景别阶梯跃迁铁律）
M3 同运镜 >2s、同景别 >3s         → WARN
M4 镜头切换数偏离 5–8 次          → INFO（15s 完播率公式，打戏向）
M5 段内镜时长之和 ≠ 段时长        → FAIL
M6 极微距 ↔ 极宏观 对跳           → INFO（仅大招/觉醒段）
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

# ============ 枚举（唯一权威，前端下拉与 MCP 均取此） ============

SHOT_SIZE = [
    "全景",
    "中景",
    "中近景",
    "近景",
    "特写",
    "极微距特写ECU",
    "极宏观大远景EWS",
]

CAMERA_VIEW = [
    "正面0°",
    "侧面90°",
    "斜角30-60°",
    "俯拍",
    "仰拍",
    "鸟瞰",
    "过肩",
]

CAMERA_MOVE = [
    "固定",
    "跟拍跟镜",
    "急速推镜",
    "急速拉镜",
    "甩镜闪切",
    "命中定格HitStop",
]

# 中景及全景严禁 90° 侧面正拍（近景/特写才允许）
WIDE_SHOTS = {"全景", "中景", "中近景"}
ECU = "极微距特写ECU"
EWS = "极宏观大远景EWS"

Severity = Literal["fail", "warn", "info"]
IssueTarget = Literal["episode", "scene", "segment", "shot"]


@dataclass
class Issue:
    rule: str
    severity: Severity
    message: str
    target: str = "segment"
    ref: dict[str, Any] = field(default_factory=dict)
    hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ShotLike:
    """最小镜头视图：ORM 对象与前端提交体都能转成它。"""

    shot_no: int
    duration_s: float
    shot_size: str
    camera_view: str
    camera_move: str
    beat_start: int = 1
    beat_end: int = 1
    anchor_character: str = ""
    action: str = ""


def _to_shot(obj: Any) -> ShotLike:
    def g(name: str, default: Any = "") -> Any:
        if isinstance(obj, dict):
            return obj.get(name, default)
        return getattr(obj, name, default)

    return ShotLike(
        shot_no=int(g("shot_no", 0)),
        duration_s=float(g("duration_s", 0) or 0),
        shot_size=str(g("shot_size", "") or ""),
        camera_view=str(g("camera_view", "") or ""),
        camera_move=str(g("camera_move", "") or ""),
        beat_start=int(g("beat_start", 1) or 1),
        beat_end=int(g("beat_end", 1) or 1),
        anchor_character=str(g("anchor_character", "") or ""),
        # M7 要判断「空镜：」开场，所以得看到 action 本身
        action=str(g("action", "") or ""),
    )


def _fmt(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".")


def validate_shots(
    shots: list[Any], segment_duration_s: float, *, allow_enum_fallback: bool = True
) -> list[Issue]:
    """对一段内的镜头做 M1~M6 校验。返回问题清单（可空）。"""
    items = sorted((_to_shot(s) for s in shots), key=lambda s: s.shot_no)
    issues: list[Issue] = []

    if not items:
        return [
            Issue(
                rule="M0",
                severity="fail",
                message="段内没有任何镜头",
                hint="至少切 1 个镜头，否则无法编译七段式",
            )
        ]

    # ---- 枚举合法性 ----
    if allow_enum_fallback:
        for s in items:
            if s.shot_size not in SHOT_SIZE:
                issues.append(
                    Issue(
                        rule="M0a",
                        severity="fail",
                        message=f"镜头{s.shot_no} 景别「{s.shot_size}」不在枚举内",
                        ref={"shot_no": s.shot_no},
                        hint=f"合法值：{' / '.join(SHOT_SIZE)}",
                    )
                )
            if s.camera_view not in CAMERA_VIEW:
                issues.append(
                    Issue(
                        rule="M0b",
                        severity="fail",
                        message=f"镜头{s.shot_no} 视角「{s.camera_view}」不在枚举内",
                        ref={"shot_no": s.shot_no},
                        hint=f"合法值：{' / '.join(CAMERA_VIEW)}",
                    )
                )
            if s.camera_move not in CAMERA_MOVE:
                issues.append(
                    Issue(
                        rule="M0c",
                        severity="fail",
                        message=f"镜头{s.shot_no} 运镜「{s.camera_move}」不在枚举内",
                        ref={"shot_no": s.shot_no},
                        hint=f"合法值：{' / '.join(CAMERA_MOVE)}",
                    )
                )

    # ---- M1：中景及全景严禁 90° 侧面正拍 ----
    for s in items:
        if s.shot_size in WIDE_SHOTS and s.camera_view == "侧面90°":
            issues.append(
                Issue(
                    rule="M1",
                    severity="fail",
                    message=f"镜头{s.shot_no}：{s.shot_size}配 90° 侧拍，会产生街机横版感、丢空间纵深",
                    ref={"shot_no": s.shot_no, "shot_size": s.shot_size},
                    hint="中景及全景必须用 30°–60° 斜角建立前后遮挡；只有近景/特写允许 90° 侧拍",
                )
            )

    # ---- M2：连续两镜同景别 + 同机位 ----
    for prev, cur in zip(items, items[1:]):
        if prev.shot_size == cur.shot_size and prev.camera_view == cur.camera_view:
            issues.append(
                Issue(
                    rule="M2",
                    severity="warn",
                    message=(
                        f"镜头{prev.shot_no}→{cur.shot_no}：连续两镜同为"
                        f"「{cur.shot_size} + {cur.camera_view}」"
                    ),
                    ref={"shot_no": cur.shot_no, "prev_shot_no": prev.shot_no},
                    hint="景别阶梯跃迁：同一景别同机位平铺会让画面停滞，换景别或换视角",
                )
            )

    # ---- M3：同运镜累计 >2s、同景别累计 >3s ----
    def streak(field_name: str) -> list[tuple[str, float, int, int]]:
        out: list[tuple[str, float, int, int]] = []
        run_val = ""
        run_total = 0.0
        run_from = 0
        run_to = 0
        for s in items:
            val = getattr(s, field_name)
            if val == run_val:
                run_total += s.duration_s
                run_to = s.shot_no
            else:
                if run_val:
                    out.append((run_val, run_total, run_from, run_to))
                run_val, run_total, run_from, run_to = val, s.duration_s, s.shot_no, s.shot_no
        if run_val:
            out.append((run_val, run_total, run_from, run_to))
        return out

    for val, total, a, b in streak("camera_move"):
        if total > 2.0 and a != b:
            issues.append(
                Issue(
                    rule="M3a",
                    severity="warn",
                    message=f"镜头{a}–{b}：同一运镜「{val}」连续 {_fmt(total)}s",
                    ref={"shot_from": a, "shot_to": b},
                    hint="同运镜 ≤2s，换运镜或切镜，否则节奏拖沓",
                )
            )

    for val, total, a, b in streak("shot_size"):
        if total > 3.0 and a != b:
            issues.append(
                Issue(
                    rule="M3b",
                    severity="warn",
                    message=f"镜头{a}–{b}：同一景别「{val}」连续 {_fmt(total)}s",
                    ref={"shot_from": a, "shot_to": b},
                    hint="同景别 ≤3s，景别阶梯要跃迁",
                )
            )

    # ---- M4：15s 完播率镜头切换数（打戏向，仅提示） ----
    total_dur = sum(s.duration_s for s in items)
    if total_dur >= 12 and segment_duration_s >= 12:
        cuts = len(items) - 1
        if cuts < 5:
            issues.append(
                Issue(
                    rule="M4",
                    severity="info",
                    message=f"{_fmt(total_dur)}s 段仅 {cuts} 次切换，低于 15s 完播率公式的 5~8 次",
                    hint="动作戏建议加密切点；纯文戏可忽略本条",
                )
            )
        elif cuts > 8:
            issues.append(
                Issue(
                    rule="M4",
                    severity="info",
                    message=f"{_fmt(total_dur)}s 段有 {cuts} 次切换，高于 5~8 次基准",
                    hint="切太碎会碎掉表演连续性；文戏可忽略本条",
                )
            )

    # ---- M5：镜时长之和 vs 段目标时长 ----
    if segment_duration_s > 0:
        diff = abs(total_dur - segment_duration_s)
        if diff > 0.05:
            issues.append(
                Issue(
                    rule="M5",
                    severity="fail",
                    message=(
                        f"镜头时长之和 {_fmt(total_dur)}s ≠ 段目标 {_fmt(segment_duration_s)}s"
                        f"（差 {_fmt(diff)}s）"
                    ),
                    hint="时长必须守恒；内容不饱满就让段诚实变短，禁止拉长氛围镜凑时",
                )
            )

    # ---- M6：极微距 ↔ 极宏观 对跳 ----
    for prev, cur in zip(items, items[1:]):
        pair = {prev.shot_size, cur.shot_size}
        if pair == {ECU, EWS}:
            issues.append(
                Issue(
                    rule="M6",
                    severity="info",
                    message=f"镜头{prev.shot_no}↔{cur.shot_no}：极微距与极宏观极限对跳",
                    ref={"shot_no": cur.shot_no},
                    hint="仅大招/觉醒段适用；普通对招用阶梯跃迁，别硬跳",
                )
            )

    # ---- 首镜锚定：必须有一个具名主体（法则21/23） ----
    # 空镜开场是合法写法：在 action 行首写「空镜：…」。之前 hint 里写了这条，
    # 但代码只认 anchor_character，导致规规矩矩标了空镜的段照样吃警告 —— 补上分支。
    first = items[0]
    if not first.anchor_character.strip():
        opener = (first.action or "").lstrip()
        if not opener.startswith("空镜"):
            issues.append(
                Issue(
                    rule="M7",
                    severity="warn",
                    message=f"镜头{first.shot_no}（首镜）未指定锚定主体",
                    ref={"shot_no": first.shot_no},
                    hint="首镜必须有一个具名主体统摄；空镜开场需在镜行首写「空镜：…」且每段至多 1 镜",
                )
            )

    empty_shots = [s for s in items if (s.action or "").lstrip().startswith("空镜")]
    if len(empty_shots) > 1:
        issues.append(
            Issue(
                rule="M7",
                severity="warn",
                message=f"段内空镜 {len(empty_shots)} 镜，超出每段 1 镜的上限",
                ref={"shot_no": empty_shots[1].shot_no},
                hint="空镜是节奏工具，一段里用两次就散了；其余镜头请给具名主体",
            )
        )

    return issues


def enum_payload() -> dict[str, Any]:
    return {
        "shot_size": SHOT_SIZE,
        "camera_view": CAMERA_VIEW,
        "camera_move": CAMERA_MOVE,
        "wide_shots_forbid_90": sorted(WIDE_SHOTS),
        "rules": [
            "M1 中景/全景禁止 90° 侧面正拍，必须 30°–60° 斜角（近景与特写才允许 90°）",
            "M2 严禁连续两镜同景别 + 同机位（景别阶梯跃迁）",
            "M3 同运镜 ≤2s、同景别 ≤3s",
            "M4 15s 内镜头切换 5–8 次（打戏向基准）",
            "M5 段内镜时长之和必须等于段目标时长",
            "M6 极微距↔极宏观对跳仅限大招/觉醒段",
            "M7 首镜必须有一个具名锚定主体",
        ],
    }


def worst_severity(issues: list[Issue]) -> str:
    if any(i.severity == "fail" for i in issues):
        return "fail"
    if any(i.severity == "warn" for i in issues):
        return "warn"
    return "ok"
