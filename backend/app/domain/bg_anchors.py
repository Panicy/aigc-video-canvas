"""背景锚点锁 · 场景背景物推导。

权威来源：short-drama-director
    - references/segment-splicing.md §背景锚点锁（2026-10-10 并入）
    - references/prompt-feeding-checklist.md §〇·补 第 20 项（C17c）
    - references/model-adapters.md §5.0.3 / §5.0.4（镜行内 6~10 字复述）

核心认知（技能原文）：
    段缝站位漂移的真凶常常不是"人物挪了位置"，而是"人物背后的东西变了"——
    人相对背景不动，站位就不会漂；锁站位 = 锁「人物与其背景锚点的相对关系」。

绑定规范：
    每段站位声明与末镜行内，为每名主要人物写明其身后或侧后方最可辨识的背景物
    （院墙 / 门框 / 窗 / 立柱 / 家具 / 桌沿 / 栏杆 / 灯位 / 车辆等），
    **禁止只写「背景不变」这类泛化词**。

本模块职责：
    1. 按场景（内/外景 + 地点特征 + 时间）从词库推导一组背景锚点
    2. 把锚点按人物顺序绑定（每人一个身后背景物，同场景可复用）
    3. 产出站点声明用行（每人一句「@人物：… 身后{锚点}清晰」）
    4. 产出末镜行用的背景锁定后缀（「背景锚点：{锚点描述}，方位与比例不变」）
    5. 提供手填数据（bg_anchor_json）与自动推导的合并入口

词库是「画面词」，不是规则词 —— 规则只在编译期翻译成画面语言（技能铁律 C12）。
"""

from __future__ import annotations

from typing import Any, Literal

# ============ 内景背景物词库 ============
# 按「最可辨识」排序：优先选能框住人物的刚性结构（墙/门/柱），再选家具
# 值是纯背景物本体（不带「身后」前缀），拼接时统一加「身后」前缀
INT_BG = [
    "青砖院墙",
    "雕花木门框",
    "糊纸窗棂",
    "红漆立柱",
    "八仙桌桌沿",
    "条案与瓷瓶",
    "屏风木框",
    "书架与卷轴",
    "木楼梯扶手",
    "灶台与铁锅",
    "门帘与门框",
    "墙画与条案",
]

# ============ 外景背景物词库 ============
EXT_BG = [
    "斑驳院墙",
    "老槐树干",
    "青石栏杆",
    "石狮子",
    "电线杆",
    "砖窑烟囱",
    "戏台立柱",
    "榕树气根",
    "砖墙与宣传标语",
    "晒谷场石磙",
    "石牌坊",
    "土坯院墙",
]

# ============ 时间 → 光色词（镜行复述用） ============
TIME_LIGHT = {
    "清晨": "晨光侧暖",
    "上午": "日光偏暖",
    "中午": "正午硬光",
    "午后": "日影偏西",
    "黄昏": "昏金光晕",
    "傍晚": "暮色渐沉",
    "夜晚": "冷蓝夜雾",
    "深夜": "昏黄油灯",
    "夜": "冷蓝夜雾",
    "凌晨": "天光未亮",
}

# 时段别名归一：用户填什么时间都尽量落到词库
_TIME_ALIAS: dict[str, str] = {}
for _k, _v in TIME_LIGHT.items():
    _TIME_ALIAS[_k] = _v
_TIME_ALIAS["拂晓"] = TIME_LIGHT["凌晨"]
_TIME_ALIAS["破晓"] = TIME_LIGHT["凌晨"]
_TIME_ALIAS["日出"] = TIME_LIGHT["清晨"]
_TIME_ALIAS["正午"] = TIME_LIGHT["中午"]
_TIME_ALIAS["午后"] = TIME_LIGHT["午后"]
_TIME_ALIAS["傍晚"] = TIME_LIGHT["傍晚"]
_TIME_ALIAS["入夜"] = TIME_LIGHT["夜晚"]
_TIME_ALIAS["月夜"] = TIME_LIGHT["夜晚"]


def time_light(time_of_day: str) -> str:
    """时间 → 光色词（6 字内）。未识别返回空串。"""
    t = str(time_of_day or "").strip()
    if not t:
        return ""
    for k, v in _TIME_ALIAS.items():
        if k in t:
            return v
    return ""


def is_interior(int_ext: str) -> bool:
    """判断是否内景。int_ext 常见值：内景 / 外景 / 内外景。"""
    s = str(int_ext or "").strip()
    if "外" in s and "内" not in s:
        return False
    return "内" in s or not s


def _pick_pool(int_ext: str) -> list[str]:
    return INT_BG if is_interior(int_ext) else EXT_BG


def _stable_hash(name: str) -> int:
    """人名稳定哈希（FNV-1a 风格，跨进程稳定）——同人跨段拿到同一锚点。"""
    h = 2166136261
    for ch in name:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def _location_hint(location: str) -> int:
    """地点名对词库做二次筛选：能对上某个词的关键子串就优先用。

    返回「命中的词」或 -1（无命中，退回池顺序）。
    """
    loc = str(location or "").strip()
    if not loc:
        return -1
    for i, word in enumerate(INT_BG + EXT_BG):
        for key in ("院墙", "门框", "窗", "柱", "桌", "案", "屏", "书", "楼梯", "灶", "帘", "画",
                    "槐", "栏", "狮", "电线", "窑", "戏台", "榕", "标语", "谷", "牌坊", "土坯"):
            if key in loc and key in word:
                return i
    return -1


def derive_for_scene(
    *,
    location: str = "",
    int_ext: str = "内景",
    time_of_day: str = "",
    character_names: list[str] | None = None,
    manual: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """给一场戏的每名人物推导一个背景锚点。

    返回 [{"name": "林渊", "anchor": "青砖院墙", "light": "冷蓝夜雾"}]

    manual 是手填库（bg_anchor_json）：[{"name", "anchor"}]，按 name 命中则优先用。
    未手填的人物走自动推导。

    锚点分配按**人名稳定哈希**（跨段同人同锚点）——背景锚点锁要的是
    「人相对背景不动」，同一个人不能因为场次在场人物列表变化就换个背景物。
    anchor 是纯背景物本体（不带「身后」前缀），供站位声明/末镜行拼接。
    """
    names = [str(n).strip() for n in (character_names or []) if str(n).strip()]
    if not names:
        return []

    pool = _pick_pool(int_ext)
    light = time_light(time_of_day)
    manual_map: dict[str, str] = {}
    for m in manual or []:
        nm = str(m.get("name") or "").strip()
        bg = str(m.get("anchor") or "").strip()
        if nm and bg:
            manual_map[nm] = bg

    hint_idx = _location_hint(location)
    out: list[dict[str, Any]] = []
    for name in names:
        bg = manual_map.get(name)
        if not bg:
            if hint_idx >= 0:
                bg = pool[hint_idx % len(pool)]
            else:
                # 人名稳定哈希：同人在任何场次拿到同一锚点
                bg = pool[_stable_hash(name) % len(pool)]
        out.append({"name": name, "anchor": bg, "light": light})
    return out


def blocking_lines(anchors: list[dict[str, Any]]) -> list[str]:
    """站位声明（段4）行：每人一句「@人物：… 身后{锚点}清晰」。

    对应技能：站位声明每人绑定身后最可辨识背景物，禁「背景不变」泛化词。
    人物描述从 anchors[i].get("desc") 取（人物设定），没有就只写名字。
    """
    lines: list[str] = []
    for a in anchors:
        nm = str(a.get("name") or "").strip()
        bg = str(a.get("anchor") or "").strip()
        desc = str(a.get("desc") or "").strip()
        if not nm or not bg:
            continue
        who = f"@{nm}"
        body = f"{who}：{desc}；身后{bg}清晰" if desc else f"{who}：身后{bg}清晰"
        lines.append(body)
    return lines


def last_shot_suffix(anchors: list[dict[str, Any]], *, mode: Literal["hold", "cut", "empty", "creative"] = "hold") -> str:
    """末镜行用的背景锁定后缀。

    - hold（尾帧定格承接）：背景锚点须与下段同级同方位 → 写死「方位与比例不变」
    - cut（换机位硬切）：只锁「同场景背景锚点不变」
    - empty（空镜过渡）：不锁（空镜段末无人物）
    - creative（技巧型转场）：同 cut（转场手法不写进正文，只锁背景）
    """
    if mode == "empty" or not anchors:
        return ""
    parts = [str(a.get("anchor") or "").strip() for a in anchors]
    bgs = [p for p in parts if p]
    if not bgs:
        return ""
    if mode == "hold":
        tail = "，方位与比例不变"
    elif mode == "creative":
        tail = "，转场前后背景不变"
    else:
        tail = "，场景背景不变"
    return "背景锚点：" + "、".join(bgs) + tail


def scene_anchor_entries(
    *,
    location: str = "",
    int_ext: str = "内景",
    time_of_day: str = "",
    manual: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """场景级背景锚点汇总（给前端展示 / 编译段2 场景资产用）。"""
    pool = _pick_pool(int_ext)
    hint = _location_hint(location)
    light = time_light(time_of_day)
    if hint >= 0:
        primary = pool[hint % len(pool)]
    elif pool:
        primary = pool[0]
    else:
        primary = ""
    return {
        "pool": pool,
        "primary": primary,
        "light": light,
        "interior": is_interior(int_ext),
        "manual": manual or [],
    }


__all__ = [
    "INT_BG",
    "EXT_BG",
    "TIME_LIGHT",
    "blocking_lines",
    "derive_for_scene",
    "is_interior",
    "last_shot_suffix",
    "scene_anchor_entries",
    "time_light",
]
