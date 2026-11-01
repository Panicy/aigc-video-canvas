"""D 锁 · 段缝衔接四模式的行为落地。

权威来源：short-drama-director `references/segment-splicing.md`。

技能原文把段缝衔接列为 **D 锁**（六道前置锁之一），四选一且**必须独立选择**：
    ① last_frame_hold 末帧定格承接（尾帧锚定法）
    ② hard_cut        换机位硬切
    ③ empty_shot     空镜过渡
    ④ creative       技巧型转场

技能原文铁律：**这些工作流规则词禁止写进投喂正文**（机检 C12 拦截）——
正文只写「画面长什么样」，规则由执行者应用。

所以本模块的职责是**在编译期把规则翻译成画面语言**，而不是把规则词写进稿子：
    ① 末镜补「收束 + 定格」的画面描述（写画面，不写"这是末帧锚定"）
    ② 强制段缝两侧换机位（视角或景别其一不同）→ 同景别时改视角
    ③ 段末补 1~2s 空镜镜行（有戏剧任务，不是"氛围空镜"）
    ④ 段缝补技巧型转场的画面描述
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 四模式的元信息（前端下拉与 MCP 均取此）
SPLICE_MODES: list[dict[str, str]] = [
    {
        "key": "last_frame_hold",
        "label": "① 末帧定格承接",
        "desc": "尾帧锚定法：段末写定格，截末帧作下段首帧。人物/场景一致性最高。",
    },
    {
        "key": "hard_cut",
        "label": "② 换机位硬切",
        "desc": "段缝两侧直接更换机位，零出图成本。最稳但需人工保证换机位。",
    },
    {
        "key": "empty_shot",
        "label": "③ 空镜过渡",
        "desc": "插 1~2s 带戏剧任务的空镜，单集 ≤3 处。文戏慢段首选。",
    },
    {
        "key": "creative",
        "label": "④ 技巧型转场",
        "desc": "相似动作/形状匹配/甩镜/闪白，单集 ≤3 处，同段不连用。",
    },
]

SPLICE_KEYS = [m["key"] for m in SPLICE_MODES]

# 末镜定格的画面写法（写画面，不写规则词）
FREEZE_TEXT = "末1秒全体人物保持当前姿态与站位、动作完全静止、画面定格"

# 收束窗（末 1 秒之前的 0.5 秒）—— 画面语言
CONVERGE_TEXT = "运动收束，摄影机推摇趋缓、人物停止大幅动作，画面进入将要停住的稳定推进"


@dataclass
class SeamDirective:
    """段缝指令：编译期翻译成画面语言的结果。"""

    mode: str
    # 末镜要追加的画面描述（收束 + 定格 / 空镜 / 转场）
    last_shot_suffix: str = ""
    # 首镜要追加的画面描述（承接 / 转场）
    first_shot_suffix: str = ""
    # 是否要求段缝两侧换机位（至少换视角/景别其一）
    require_camera_change: bool = False
    # 是否需要在段末插入空镜
    need_empty_shot: bool = False
    # 空镜时长预算（秒）
    empty_shot_seconds: float = 0.0
    # 给用户的说明（不进投喂正文）
    note: str = ""


def seam_directive(mode: str, *, is_last_segment: bool = False) -> SeamDirective:
    """按 D 锁模式给出段缝指令。

    is_last_segment=True 时不写定格（整集最后一段没有下段要接）。
    """
    m = (mode or "hard_cut").strip()

    if m == "last_frame_hold":
        if is_last_segment:
            return SeamDirective(
                mode=m,
                note="整集最后一段，无需定格承接（没有下段要接）",
            )
        return SeamDirective(
            mode=m,
            last_shot_suffix=f"{CONVERGE_TEXT}；{FREEZE_TEXT}",
            require_camera_change=False,  # ① 走同档承接，不强制换机位
            note="末镜需收束 + 末 1 秒定格，剪辑时整秒剪除；截出的尾帧作下一段首帧参考",
        )

    if m == "hard_cut":
        return SeamDirective(
            mode=m,
            require_camera_change=True,
            note="段缝两侧须换视角或换景别其一（禁同机位硬接），景别落差 ≤1 级",
        )

    if m == "empty_shot":
        return SeamDirective(
            mode=m,
            need_empty_shot=True,
            empty_shot_seconds=1.5,
            require_camera_change=True,
            note="段末插 1~2s 带戏剧任务的空镜（情绪落地/声先入/时空转场），单集 ≤3 处",
        )

    if m == "creative":
        return SeamDirective(
            mode=m,
            require_camera_change=True,
            note="段缝用技巧型转场（相似动作/形状匹配/前景遮挡/甩镜/闪白/画中画/J-cut），单集 ≤3 处",
        )

    return SeamDirective(mode=m, require_camera_change=True, note="未识别的段缝模式，按硬切处理")


def apply_camera_change(
    first_shot: dict[str, Any] | None,
    last_shot: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, str]:
    """hard_cut / 空镜 / 技巧型转场：保证段缝两侧不是同机位。

    做法：若两侧景别**且**视角完全相同，把首镜视角换成一个不同的合法值。
    返回 (改后的首镜, 说明)。

    技能原文：禁同机位硬接 —— 指的是「同景别**且**同视角」，不是禁同景别。
    同景别换视角是合法的剪辑关系。
    """
    if not first_shot or not last_shot:
        return first_shot, ""

    same_size = str(first_shot.get("shot_size") or "") == str(last_shot.get("shot_size") or "")
    same_view = str(first_shot.get("camera_view") or "") == str(last_shot.get("camera_view") or "")
    if not (same_size and same_view):
        return first_shot, ""

    # 从系统合法视角里挑一个跟末镜不同的
    from app.domain.camera_rules import CAMERA_VIEW

    cur = str(first_shot.get("camera_view") or "")
    alt = next((v for v in CAMERA_VIEW if v != cur), "")
    if not alt:
        return first_shot, ""
    new_shot = {**first_shot, "camera_view": alt}
    return new_shot, f"首镜视角 {cur} → {alt}（段缝禁同机位硬接）"


def empty_shot_line(location: str, time_of_day: str, duration_s: float = 1.5) -> str:
    """空镜过渡镜行（满血格式：景别 · 视角 · 运镜 + 声音 + 台词：无）。

    技能原文要求：空镜必须写出现实画面，禁「氛围空镜一片」式懒写。
    """
    place = "·".join(x for x in (location, time_of_day) if x)
    return (
        f"[空镜] 中景 · 正面0° · 固定。{place or '场景局部'}空镜，"
        f"环境细节静置，无人物入画。声音：环境音延续。台词：无。"
    )


__all__ = [
    "CONVERGE_TEXT",
    "FREEZE_TEXT",
    "SPLICE_KEYS",
    "SPLICE_MODES",
    "SeamDirective",
    "apply_camera_change",
    "empty_shot_line",
    "seam_directive",
]
