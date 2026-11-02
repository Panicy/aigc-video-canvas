"""剧本文本解析器（规则版，不调 LLM）。

把一段「人写的剧本」解析成 `upsert_episode` 同构的结构：
集信息 + cast（人物）+ props（道具）+ scenes（场 → 节拍）。

**设计取舍**（为什么是规则而不是 LLM）：
1. 中文剧本格式规律极强：场头（「场景一 / 第3场 / 内景·沈家堂屋·夜」）、
   对话（「沈砚秋：……」）、动作（叙述行）——正则能稳拿 90% 的结构。
2. 零成本、零延迟、离线可用；LLM 增强作为可选后置步骤（补 desc/role）。
3. 道具是重灾区：「他把书合上」里的「书」是不是关键道具，规则判断不了 ——
   所以规则层只产候选；最终是否成为生产资产交给 sd-asset-engine。
   书名号也可能只是作品名、文件名或标题，绝不能直接当高置信道具。

**节拍粒度**：一行一个 beat。对话行 → dialogue，其余叙述 → action。
不猜 emotion —— 「他心中一紧」这种情绪句规则识别误报高，留给导演台补。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# ---------------- 场头 ----------------

# 「场景一：」「场景3:」「第 2 场」「第三幕」
# 允许 Markdown 井号前缀（技能格式的场头都带 ##）
_SCENE_HEAD = re.compile(
    r"^\s*#*\s*(?:场景\s*[一二三四五六七八九十百\d]+\s*[：:、]?\s*|第\s*[一二三四五六七八九十百\d]+\s*[场幕]\s*[：:]?\s*)(.*)$"
)
# 「内景·沈家堂屋·夜」「外景 河边 黄昏」「内外景：书房」
_IE_HEAD = re.compile(r"^\s*#*\s*(内景|外景|内外景)[\s·:：、]+(.+)$")
# 纯分隔线（弱场头：两侧都是内容时才认为是换场）
_RULE_LINE = re.compile(r"^\s*(?:△+|▲+|─{3,}|={3,}|-{3,}|\*{3,})\s*$")

# ---------------- 技能 §6.7「干净正式剧本」格式 ----------------
# 漫剧老李 sd-script-engine §6.7 规定的权威格式：
#     # 第001集｜工作标题
#     ## EP001-SC01｜内·旧仓库·夜
#     出场：林遥、周叔
#     ▲ 铁门落锁。
#     周叔（伸手）：放下。
#
# 平台原先只认「第N集 / 第N场 / 内景·地点」那套，于是智能体读了技能、
# 按技能格式写出来的稿子在解析器里全糊成一坨：集头认不出、场头认不出、
# 「- EPISODE_ID：EP001」这类元信息行还变成了动作拍。
# 这里把技能格式补上 —— 两套格式并存，平台老格式继续能用。
#
# 场头：## EP001-SC01｜内·旧仓库·夜
_SKILL_SCENE_HEAD = re.compile(
    r"^\s*#{0,4}\s*EP\s*(\d{2,4})\s*-\s*SC\s*(\d{1,3})\s*[｜|]\s*(.+?)\s*$"
)
# 常见正式剧本场头：
#     ### 01-1 内·周记茶室·日（0—30秒）
#     02-3 外·赛事中心门口·连续（55-90秒）
# 前一段是集号、后一段是场号；末尾时码只用于编排，不属于地点。
_NUMBERED_SCENE_HEAD = re.compile(
    r"^\s*#{0,6}\s*(\d{1,3})\s*[-—–]\s*(\d{1,3})\s*[：:]?\s*(.+?)\s*$"
)
_SCENE_TIME_RANGE = re.compile(
    r"\s*[（(]\s*(?P<start>\d+(?:\.\d+)?)\s*"
    r"(?:[-—–~～至]\s*(?P<end>\d+(?:\.\d+)?))?\s*秒\s*[）)]\s*$"
)
# 「- EPISODE_ID：EP001」「- DURATION_TARGET：90 秒」—— 头部元信息，不是正文
_SKILL_META_LINE = re.compile(r"^\s*[-*]\s*[A-Z][A-Z0-9_]{2,}\s*[：:]")
# 「## 本集结束」—— 分节标记，其后的动作拍仍属于当前场
_SKILL_SECTION_MARK = re.compile(r"^\s*#{1,4}\s*本集结束\s*$")
# 动作行前缀标记：「▲ 铁门落锁。」的 ▲ 是记号，不是正文
_ACTION_MARK = re.compile(r"^\s*[▲△]\s*")
# 场尾连续性标记：「外·旧仓库后巷·连续」里的「连续」
_CONTINUITY_WORDS = ("连续", "接上", "同上")

_TIME_WORDS = (
    "次日清晨|次日上午|次日中午|次日下午|次日傍晚|次日夜|次日早|"
    "翌日清晨|翌日上午|翌日中午|翌日下午|翌日傍晚|翌日夜|翌日早|"
    "凌晨|黎明|清晨|早晨|早上|上午|午前|中午|午后|下午|"
    "傍晚|黄昏|日落|入夜|深夜|夜间|夜里|夜|日|白天|日中|稍后"
)
_TIME_RE = re.compile(_TIME_WORDS)

# ---------------- 对话 ----------------

# 「沈砚秋：……」「沈砚秋（低声）：……」「沈砚秋/柳妈：……」
# 说话人 1~10 字：单字名（甲/乙/王/李）在中文剧里很常见，不能卡 2 字下限，
# 否则「乙：走。」整句被当成动作拍，台词字数统计直接归零。
_DIALOGUE = re.compile(r"^\s*([\u4e00-\u9fa5A-Za-z0-9·/／]{1,10})(?:\s*[（(][^）)]{1,12}[）)])?\s*[：:]\s*(.*)$")
# 多人「A / B：」「A/B：」
_MULTI_SPEAKER = re.compile(r"^[\u4e00-\u9fa5A-Za-z0-9·]{1,10}(?:\s*/\s*[\u4e00-\u9fa5A-Za-z0-9·]{1,10})+$")

# 这些前缀不是人物，是剧本标注（OS/VO/画面/音乐……）
_NON_SPEAKER = {
    "画面", "音乐", "音效", "声音", "字幕", "旁白", "解说", "说明", "注", "注释",
    "镜头", "特写", "全景", "中景", "近景", "景别", "运镜", "转场", "淡入", "淡出",
    "切", "叠化", "画外音", "提示", "备注", "标题", "剧名", "集名", "时间", "地点",
}

# 说话者名字里出现这些片段 → 是叙述句的冒号（「林小满心里门儿清:……」），不是台词
_SPEAKER_STOP = (
    "的", "心里", "背后", "浑身", "眼前", "耳边", "突然", "顿时", "下意识",
    "冷笑", "皱眉", "愣", "转身", "抬头", "低头", "声音", "一边", "这才",
)

# 模型偶尔把表演状态直接粘在冒号前：
# 「陈婆婆头也不抬：不打。」/「小杨猛地拍桌而起：再来！」。
# 这仍是台词，冒号前的动作不能变成一个新角色资产。
_SPEAKER_ACTION_MARKERS = (
    "头也不抬", "一步", "慢慢", "猛地", "重新", "僵住", "脸白了", "凑近",
    "抬头", "低头", "冷笑", "皱眉", "转身", "咬牙", "站起", "起身",
    "压低声音", "沉声", "轻声", "高声", "喊道", "说道",
)


def _normalize_speaker_name(raw: str) -> str:
    """把「角色名+表演状态」归一为角色名，避免污染人物与资产清单。"""
    name = (raw or "").strip()
    for marker in _SPEAKER_ACTION_MARKERS:
        idx = name.find(marker)
        if 1 <= idx <= 6:
            return name[:idx].strip()
    return name

# ---------------- 道具 ----------------

# 书名号内容：可能是书/文件，也可能只是标题。只能做候选，不能自动落库。
_PROP_BOOK = re.compile(r"《([^》《]{1,16})》")
_NON_PROP_TITLE_CONTEXT = re.compile(
    r"(?:新建|创建|修改|输入|写下|显示|片名|标题|作品名|剧名|文件名|命名|名为|叫作)\s*$"
)
# 低置信：量词 + 名词（只做候选，人工勾选）
# 名词限 1~3 字：中文器物名极少超过 3 字，再长多半是「一挑三」式误截断
_PROP_MEASURE = re.compile(
    r"(?:一|两|数|几)\s*(把|个|幅|只|件|枚|根|盏|方|面|首|杯|册|卷|串|顶|袭|匹|尊|口|台|架|对|副|贴)"
    r"([\u4e00-\u9fa5]{1,3})"
)
# 量词候选里这些名词不是道具（人/人体/场所/抽象）
_PROP_STOP_NOUNS = {
    "人", "男子", "女子", "男人", "女人", "老人", "孩子", "男孩", "女孩", "众人", "人群",
    "手", "眼", "眼睛", "脸", "背影", "头", "脚", "身影", "尸体", "客人", "仆人", "侍卫",
    "屋子", "堂屋", "院子", "书房", "门", "窗", "路", "街", "巷", "山", "水", "天", "地",
    "话", "声", "气", "光", "影子", "消息", "命令", "秘密", "事情", "风声", "雨声",
    "凉气", "热气", "暖气", "公道", "大牌", "手气", "人气", "脾气", "气氛", "底气",
}

# ---------------- 出场人物行 ----------------
# 「出场人物：沈砚秋、柳妈」「人物：白先生」
_CAST_LINE = re.compile(r"^\s*(?:出场人物|出场|人物|角色)\s*[：:]\s*(.+)$")

# ---------------- 集标题 ----------------
# 「第一集 收银台前的杀机」「第3集：翻本」「第十二集·决战」
# 技能格式：「# 第001集｜工作标题」（Markdown 井号 + 全角竖线）
_EPISODE_HEAD = re.compile(
    r"^\s*#*\s*第\s*([一二三四五六七八九十百\d]+)\s*集\s*[：:、·\-—｜|]?\s*(.*)$"
)
# 全本结束标记。其后的核牌表、规则附录、创作笔记都不是最后一集正文。
_SERIES_END = re.compile(r"^\s*(?:\*{0,2})\s*(?:全剧终|剧终)\s*[。.!！]?\s*(?:\*{0,2})\s*$")

# ---------------- 梗概 ----------------
# 全剧：「故事梗概：……」「剧情简介：……」（可多行，到下一个空行/集头为止）
_LOGLINE_FULL = re.compile(r"^\s*(?:故事梗概|剧情简介|全剧梗概|故事简介|梗概)\s*[：:]\s*(.*)$")
# 单集：「本集梗概：……」
_LOGLINE_EP = re.compile(r"^\s*(?:本集梗概|本集简介|本集内容)\s*[：:]\s*(.*)$")

# ---------------- 人物小传块 ----------------
# 「人物小传：」独占一行，块内「名字（定位）：外貌描述」→ cast desc（不产节拍）
_BIO_HEAD = re.compile(
    r"^\s*#*\s*(?:主要人物|人物小传|人物设定|人物表|角色小传)\s*[：:]?\s*$"
)


def _clean_markdown_text(text: str) -> str:
    """清掉标题井号和整行强调符，保留真正的文字。"""
    value = re.sub(r"^\s*#{1,6}\s*", "", text or "").strip()
    value = re.sub(r"^\*{1,3}(.+?)\*{1,3}$", r"\1", value).strip()
    return value


def _is_title_candidate(text: str) -> bool:
    """判断全剧/单集开头是否是一行 Markdown 或纯文本标题。"""
    value = _clean_markdown_text(text)
    return bool(
        value
        and len(value) <= 32
        and "：" not in value
        and ":" not in value
        and not _SCENE_HEAD.match(text)
        and not _IE_HEAD.match(text)
        and not _SKILL_SCENE_HEAD.match(text)
        and not _NUMBERED_SCENE_HEAD.match(text)
        and not _SKILL_META_LINE.match(text)
        and not _SKILL_SECTION_MARK.match(text)
        and not _CAST_LINE.match(text)
        and not _EPISODE_HEAD.match(text)
        and not _LOGLINE_FULL.match(text)
        and not _BIO_HEAD.match(text)
    )


@dataclass
class ParsedScript:
    title: str = ""
    logline: str = ""
    cast: list[dict[str, Any]] = field(default_factory=list)
    props: list[dict[str, Any]] = field(default_factory=list)
    scenes: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_episode_payload(
        self, *, episode_no: int, target_duration_s: int = 0, logline: str = ""
    ) -> dict[str, Any]:
        """转成 upsert_episode 的 episode 结构（前端确认后直接可提交）。"""
        return {
            "episode_no": episode_no,
            "title": self.title or f"第 {episode_no} 集",
            "logline": logline or self.logline,
            "target_duration_s": target_duration_s,
            "cast": [dict(c) for c in self.cast],
            # 只落高置信 + 用户勾选的（前端勾选后会把 confidence 删掉或标 confirmed）
            "props": [
                {"name": p["name"], "desc": p.get("desc", ""), "scene_no": p.get("scene_no", 0)}
                for p in self.props
                if p.get("confirmed") or p.get("confidence") == "high"
            ],
            "scenes": [dict(s) for s in self.scenes],
        }

    def stats(self) -> dict[str, Any]:
        beats = sum(len(s.get("beats") or []) for s in self.scenes)
        est = sum(
            b.get("est_seconds") or 0 for s in self.scenes for b in (s.get("beats") or [])
        )
        return {
            "scenes": len(self.scenes),
            "beats": beats,
            "cast": len(self.cast),
            "props_high": sum(1 for p in self.props if p.get("confidence") == "high"),
            "props_candidate": sum(1 for p in self.props if p.get("confidence") == "candidate"),
            "est_seconds": round(est, 1),
        }


def _cn_num(text: str) -> int | None:
    """中文数字 → int。支持到 999。"""
    if text is None:
        return None
    text = str(text).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    digits = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if text in digits:
        return digits[text]
    if text.startswith("十"):
        return 10 + digits.get(text[1:], 0)
    if text.endswith("十"):
        return digits.get(text[:-1], 1) * 10
    m = re.match(r"^([一二三四五六七八九])十([一二三四五六七八九])$", text)
    if m:
        return digits[m.group(1)] * 10 + digits[m.group(2)]
    return None


def _split_time_and_place(rest: str) -> tuple[str, str, str]:
    """从场头剩余文本里拆「地点」「时刻」「内外标记」。

    「沈家堂屋 夜」→ (沈家堂屋, 夜, '')；
    「日 内 兴义麻将馆」→ (兴义麻将馆, 日, '内景')；
    「内景·沈家堂屋·夜」→ (沈家堂屋, 夜, '内景')；
    「沈家堂屋」→ (沈家堂屋, '', '')。

    时刻词在末尾或任意位置都认；认出来后从地点里剔掉。

    **内外标记必须单独摘出来**：平台的场头格式是「第1场 日 内 地点」，
    早先只认「内景/外景」全称，单字「内/外」全留在地点里 ——
    于是 int_ext 是空的，而 bg_anchors.is_interior('') 默认为内景，
    **外景的场会拿到室内背景池**，出图直接穿帮。
    """
    tod = ""
    m = _TIME_RE.search(rest)
    if m:
        tod = m.group(0)
        rest = (rest[: m.start()] + rest[m.end() :]).strip(" ·:：、,，")
    # 内外标记：全称（内景/外景/内外景）优先，单字（内/外/内外）次之
    ie = ""
    mi = re.match(r"^\s*(内外景|内景|外景|内外|内|外)\s*[·:：、\s]+", rest)
    if mi:
        raw = mi.group(1)
        ie = {"内": "内景", "外": "外景", "内外": "内外景"}.get(raw, raw)
        rest = rest[mi.end() :]
    loc = rest.strip(" ·:：、,，")[:64]
    return loc, tod[:16], ie


def _est_dialogue_seconds(text: str) -> float:
    # 技能 F 铁律：台词按 3.5~6 字/秒倒推，取中 4.5
    return max(1.0, round(len(text) / 4.5, 1)) if text else 2.0


def _split_skill_scene(rest: str) -> tuple[str, str, str]:
    """技能 §6.7 场头尾段 → (内外标记, 地点, 时刻)。

    技能格式是「内·旧仓库·夜」「外·旧仓库后巷·连续」——
    内外标记在最前，且用的是单字「内/外」而不是平台的「内景/外景」。
    时刻词在末尾（技能还多一个「连续」表示承接上一场时间）。
    """
    ie = ""
    s = (rest or "").strip()
    # 1) 剥掉开头的内外标记（单字或全称）
    for mark in ("内外景", "内景", "外景", "内外", "内", "外"):
        if s.startswith(mark):
            ie = "内外景" if mark == "内外" else ("内景" if mark == "内" else ("外景" if mark == "外" else mark))
            s = s[len(mark) :].strip(" ·:：、")
            break
    # 2) 末尾若是时刻词或「连续」，摘出来
    tod = ""
    parts = [p.strip() for p in re.split(r"[·:：、]", s) if p.strip()]
    if parts:
        last = parts[-1]
        if last in _CONTINUITY_WORDS or _TIME_RE.fullmatch(last):
            tod = last
            parts = parts[:-1]
    # 3) 剩下的都是地点
    loc = "·".join(parts)
    return ie, loc, tod


def _est_action_seconds(text: str) -> float:
    return max(2.0, round(len(text) / 6, 1)) if text else 2.0


def _scene_time_range(text: str) -> tuple[str, int, int]:
    """摘出场头末尾的时码，并保留可落库的起止秒。

    ``01-1 内·茶室·日（0—30秒）`` 不能只删掉括号：它是人写剧本给出的
    权威节拍区间。没有范围或范围非法时返回 0, 0，继续使用字数估时。
    """
    value = text or ""
    match = _SCENE_TIME_RANGE.search(value)
    if not match:
        return value.strip(), 0, 0
    start = int(round(float(match.group("start") or 0)))
    end_raw = match.group("end")
    end = int(round(float(end_raw))) if end_raw is not None else 0
    if end <= start:
        start = end = 0
    return value[: match.start()].strip(), start, end


def _fit_beats_to_scene_range(beats: list[dict[str, Any]], duration_s: int) -> None:
    """按已有相对权重把场次时长分给各拍，整数秒总和严格等于场次区间。"""
    target = max(0, int(duration_s or 0))
    if not beats or target <= 0:
        return
    count = len(beats)
    weights = [max(0.1, float(beat.get("est_seconds") or 1)) for beat in beats]
    # 正常剧本一拍至少一秒；极端情况下拍数多于秒数，只能允许部分拍为 0 秒，
    # 仍优先尊重作者明确写下的场次时码。
    base = 1 if target >= count else 0
    remaining = target - base * count
    total_weight = sum(weights) or float(count)
    raw_extras = [remaining * weight / total_weight for weight in weights]
    extras = [int(value) for value in raw_extras]
    remainder = remaining - sum(extras)
    order = sorted(
        range(count),
        key=lambda index: raw_extras[index] - extras[index],
        reverse=True,
    )
    for index in order[:remainder]:
        extras[index] += 1
    for beat, extra in zip(beats, extras, strict=True):
        beat["est_seconds"] = base + extra


def parse_script_text(text: str) -> ParsedScript:
    """主入口。输入剧本文本，输出结构化草稿（不落库）。"""
    result = ParsedScript()
    if not text or not text.strip():
        result.warnings.append("文本为空")
        return result

    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "").split("\n")
    lines = [ln.rstrip() for ln in raw_lines]

    # ---- 标题：第一个非空短行（支持 Markdown H1）作为候选 ----
    # 注意排除技能格式的场头：「## EP002-SC01｜内·茶楼·日」正好 20 字且不含冒号，
    # 早先会被当成剧名吃掉，紧跟其后的场头就丢了 —— 第 2 集只剩一个「第 1 场」空壳。
    body_start = 0
    for i, ln in enumerate(lines[:6]):
        s = ln.strip()
        if not s:
            continue
        if _is_title_candidate(s):
            result.title = _clean_markdown_text(s)[:64]
            body_start = i + 1
        break

    scenes: list[dict[str, Any]] = []
    cast_counter: dict[str, int] = {}
    cast_lines: dict[str, list[str]] = {}
    cast_bio: dict[str, str] = {}
    scene_chars: dict[int, set[str]] = {}
    props_high: dict[str, dict[str, Any]] = {}
    props_cand: dict[str, dict[str, Any]] = {}
    cur_scene: dict[str, Any] | None = None
    in_bio = False  # 人物小传块内

    def flush_scene() -> None:
        nonlocal cur_scene
        if cur_scene and (cur_scene.get("beats") or cur_scene.get("location")):
            # 分隔线(△/---)造成的空壳场(占位地点、无节拍)直接丢，不落库
            placeholder = cur_scene.get("location") == f"第 {cur_scene.get('scene_no')} 场"
            if placeholder and not cur_scene.get("beats"):
                cur_scene = None
                return
            source_start_s = int(cur_scene.get("source_start_s") or 0)
            source_end_s = int(cur_scene.get("source_end_s") or 0)
            if source_end_s > source_start_s:
                _fit_beats_to_scene_range(
                    cur_scene.get("beats") or [], source_end_s - source_start_s
                )
            cur_scene["characters"] = sorted(scene_chars.get(cur_scene["scene_no"], set()))
            scenes.append(cur_scene)
        cur_scene = None

    def new_scene(
        no: int,
        rest: str,
        *,
        time_of_day: str | None = None,
        int_ext: str | None = None,
        source_start_s: int = 0,
        source_end_s: int = 0,
    ) -> None:
        nonlocal cur_scene
        flush_scene()
        loc, tod, ie = _split_time_and_place(rest)
        cur_scene = {
            "scene_no": no,
            "location": loc or f"第 {no} 场",
            # 技能格式已经自己拆好地点/时刻/内外了，别再被 _split_time_and_place 覆盖
            "time_of_day": tod if time_of_day is None else time_of_day,
            "int_ext": ie if int_ext is None else int_ext,
            "source_start_s": max(0, int(source_start_s or 0)),
            "source_end_s": max(0, int(source_end_s or 0)),
            "dramatic_goal": "",
            "power_geometry": "",
            "beats": [],
        }

    scene_no = 0
    for ln in lines[body_start:]:
        s = ln.strip()
        if not s:
            continue

        # 0. 本集梗概行（「本集梗概：……」——不进节拍，存下来）
        m = _LOGLINE_EP.match(s)
        if m:
            result.logline = m.group(1).strip()[:2000]
            continue

        # 0b. 人物小传块：「人物小传：」起，块内「名字（定位）：外貌」→ cast desc
        if _BIO_HEAD.match(s):
            in_bio = True
            continue
        if in_bio:
            mb = _DIALOGUE.match(s)
            if mb and mb.group(1).strip() and mb.group(1).strip() not in _NON_SPEAKER:
                nm = mb.group(1).strip()
                cast_bio[nm] = mb.group(2).strip()[:200]
                cast_counter.setdefault(nm, 0)
                cast_lines.setdefault(nm, [])
                continue
            in_bio = False  # 块结束（遇到场头/集头/自由行），本行继续按正常规则走

        # 1. 显式场头
        # Markdown 正式剧本：「### 01-1 内·周记茶室·日（0—30秒）」
        m = _NUMBERED_SCENE_HEAD.match(s)
        if m:
            scene_no += 1
            rest, source_start_s, source_end_s = _scene_time_range(m.group(3))
            ie, loc, tod = _split_skill_scene(rest)
            new_scene(
                scene_no,
                loc,
                time_of_day=tod,
                int_ext=ie,
                source_start_s=source_start_s,
                source_end_s=source_end_s,
            )
            continue
        m = _SCENE_HEAD.match(s)
        if m:
            scene_no += 1
            rest, source_start_s, source_end_s = _scene_time_range(m.group(1))
            new_scene(
                scene_no,
                rest,
                source_start_s=source_start_s,
                source_end_s=source_end_s,
            )
            continue
        m = _IE_HEAD.match(s)
        if m:
            # 「内景·沈家堂屋·夜」/「外景 河边 黄昏」——行首即场头，无条件开新场
            scene_no += 1
            rest, source_start_s, source_end_s = _scene_time_range(s)
            new_scene(
                scene_no,
                rest,
                source_start_s=source_start_s,
                source_end_s=source_end_s,
            )
            continue
        # 1b. 技能格式场头：「## EP001-SC01｜内·旧仓库·夜」
        # 尾段是「内外·地点·时刻」，顺序和平台的「内景·地点·夜」不同，
        # 所以要自己拆：内/外/内外 → 内外标记，余下按「地点·时刻」切。
        m = _SKILL_SCENE_HEAD.match(s)
        if m:
            scene_no += 1
            rest, source_start_s, source_end_s = _scene_time_range(m.group(3))
            ie, loc, tod = _split_skill_scene(rest)
            new_scene(
                scene_no,
                loc,
                time_of_day=tod,
                int_ext=ie,
                source_start_s=source_start_s,
                source_end_s=source_end_s,
            )
            continue
        # 1c. 头部元信息行（「- EPISODE_ID：EP001」）：不是正文，跳过
        if _SKILL_META_LINE.match(s):
            continue
        # 1d. 「## 本集结束」是分节标记，其后动作拍仍属于当前场
        if _SKILL_SECTION_MARK.match(s):
            continue
        if _RULE_LINE.match(s):
            # 分隔线：只有当前场已有内容时才换场（避免开头装饰线造空场）
            if cur_scene and cur_scene.get("beats"):
                scene_no += 1
                new_scene(scene_no, "")
            continue

        # 2. 出场人物行
        m = _CAST_LINE.match(s)
        if m:
            names = re.split(r"[、,，/／\s]+", m.group(1))
            for n in names:
                n = n.strip(" 。；;·")
                if n and len(n) <= 10:
                    cast_counter.setdefault(n, 0)
                    cast_lines.setdefault(n, [])
                    if cur_scene is not None:
                        scene_chars.setdefault(cur_scene["scene_no"], set()).add(n)
            continue

        # 3. 还没有任何场 → 把裸文本归到第 1 场（容忍没写场头的剧本）
        if cur_scene is None:
            scene_no = 1
            new_scene(1, "")

        # 4. 对话行
        # 技能格式的动作行带 ▲ 记号（「▲ 铁门落锁。」）。模型偶尔会把 ▲ 也
        # 加到台词行上（「▲ 阿青：今日只当见证。」）—— 那行其实是台词，
        # 先剥掉记号再判对话，否则台词被当成动作，角色表里就少一个人。
        s_body = _ACTION_MARK.sub("", s).strip() or s
        had_action_mark = bool(_ACTION_MARK.match(s))
        m = _DIALOGUE.match(s_body)
        raw_speaker = m.group(1).strip() if m else ""
        if raw_speaker and re.search(r"[/／]", raw_speaker):
            speaker = "/".join(
                _normalize_speaker_name(x)
                for x in re.split(r"[/／]", raw_speaker)
                if x.strip()
            )
        else:
            speaker = _normalize_speaker_name(raw_speaker)
        # 叙述句的冒号（「林小满心里门儿清:……」）不是台词：说话者含「的」或
        # 心理/动作片段时判非人物
        is_narration = any(w in speaker for w in _SPEAKER_STOP)
        is_speaker = (
            bool(m)
            and speaker not in _NON_SPEAKER
            and not _PROP_BOOK.search(speaker)
            and not is_narration
            # 「▲ 当前阶段总分：……」这类带冒号的动作说明不是人物台词。
            # 若模型误给台词加了 ▲，只放行此前已经作为说话人出现过的名字。
            and (not had_action_mark or speaker in cast_counter)
        )
        if is_speaker and _MULTI_SPEAKER.match(speaker):
            speakers = [x.strip() for x in re.split(r"\s*/\s*", speaker) if x.strip()]
        elif is_speaker:
            speakers = [speaker]
        else:
            speakers = []

        if speakers:
            dialogue = m.group(2).strip()
            for sp in speakers:
                cast_counter[sp] = cast_counter.get(sp, 0) + 1
                cast_lines.setdefault(sp, []).append(dialogue[:60])
                scene_chars.setdefault(cur_scene["scene_no"], set()).add(sp)
            cur_scene["beats"].append(
                {
                    "kind": "dialogue",
                    "characters": speakers,
                    "dialogue": dialogue,
                    "action": "",
                    "est_seconds": _est_dialogue_seconds(dialogue),
                }
            )
        else:
            # 技能格式的动作行带 ▲ 记号：「▲ 铁门落锁。」—— 记号不是正文，剥掉
            action_text = _ACTION_MARK.sub("", s).strip() or s
            cur_scene["beats"].append(
                {
                    "kind": "action",
                    "characters": [],
                    "dialogue": "",
                    "action": action_text,
                    "est_seconds": _est_action_seconds(action_text),
                }
            )

        # 5. 道具抽取（从当前行）
        for pm in _PROP_BOOK.finditer(s):
            name = pm.group(1).strip()
            left_context = s[max(0, pm.start() - 18) : pm.start()]
            # “新建标题《罗桂香的一下午》”描述的是内容命名，不是画面里的实体道具。
            if _NON_PROP_TITLE_CONTEXT.search(left_context):
                continue
            if name and name not in props_high and name not in props_cand:
                props_cand[name] = {
                    "name": name,
                    "desc": "",
                    "confidence": "low",
                    "source": "书名号文本（需资产智能体确认）",
                    "scene_no": cur_scene["scene_no"],
                }
        for pm in _PROP_MEASURE.finditer(s):
            noun = pm.group(2)
            if noun.endswith("的"):
                noun = noun[:-1]
            if not noun or noun in _PROP_STOP_NOUNS or noun in props_high or noun in props_cand:
                continue
            # 名词本身已作为其他道具的一部分则跳过
            if any(noun in p["name"] or p["name"] in noun for p in props_high.values()):
                continue
            props_cand[noun] = {
                "name": noun,
                "desc": "",
                "confidence": "candidate",
                "source": f"量词结构「{pm.group(0)}」",
                "scene_no": cur_scene["scene_no"],
            }

    flush_scene()

    # ---- 汇总人物（按出场次数降序；desc 来自人物小传块）----
    for name, cnt in sorted(cast_counter.items(), key=lambda kv: -kv[1]):
        result.cast.append(
            {
                "name": name,
                "role": "",
                "desc": cast_bio.get(name, ""),
                "mentions": cnt,
                "sample_lines": cast_lines.get(name, [])[:2],
            }
        )

    # ---- 道具：高置信在前，候选在后 ----
    result.props = list(props_high.values()) + list(props_cand.values())

    # ---- 编号 beat_no ----
    # 丢过空壳场后场号不能跳：统一重排为连续 1..N
    for i, sc in enumerate(scenes, 1):
        sc["scene_no"] = i
    for sc in scenes:
        for i, b in enumerate(sc["beats"], 1):
            b["beat_no"] = i
        # beats 列表里 beat_no 放最后加，保持字段顺序可读
        sc["beats"] = [
            {
                "beat_no": b["beat_no"],
                "kind": b["kind"],
                "characters": b.get("characters") or [],
                "dialogue": b.get("dialogue", ""),
                "action": b.get("action", ""),
                "stage_note": "",
                "tone": "",
                "est_seconds": b.get("est_seconds", 2),
            }
            for b in sc["beats"]
        ]

    result.scenes = scenes

    if not scenes:
        result.warnings.append("没有解析出任何场次——检查是否缺少「场景/第N场/内景」这类场头")
    if not cast_counter:
        result.warnings.append("没有识别到对话人物——格式应为「角色名：台词」")
    if props_cand:
        result.warnings.append(
            f"有 {len(props_cand)} 件量词候选道具（如「{list(props_cand)[0]}」），误报率高，请人工勾选"
        )
    return result


def result_to_dict(r: ParsedScript) -> dict[str, Any]:
    return {
        "title": r.title,
        "logline": r.logline,
        "cast": r.cast,
        "props": r.props,
        "scenes": r.scenes,
        "warnings": r.warnings,
        "stats": r.stats(),
    }


# ---------------- 多集拆分 ----------------


@dataclass
class EpisodeDraft:
    """一集的草稿：集号 + 集标题 + 本集梗概 + 解析结果。"""

    episode_no: int
    title: str
    logline: str
    parsed: ParsedScript


@dataclass
class FullParse:
    """全本解析结果：剧名 + 全剧梗概 + 逐集草稿。"""

    title: str = ""
    logline: str = ""
    episodes: list[EpisodeDraft] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _scan_bios(lines: list[str]) -> dict[str, str]:
    """全剧级扫描「人物小传」块 → {名字: 描述}（每集 cast 都合并它）。"""
    bios: dict[str, str] = {}
    in_bio = False
    for ln in lines:
        s = ln.strip()
        if _BIO_HEAD.match(s):
            in_bio = True
            continue
        if in_bio:
            if not s:
                continue
            # Markdown 人物表：「| 周野，27岁 | 家电维修工，…… |」
            if s.startswith("|") and s.endswith("|"):
                cells = [cell.strip() for cell in s.strip("|").split("|")]
                if len(cells) >= 2:
                    left, desc = cells[0], cells[1]
                    if (
                        left not in {"人物", "角色", "姓名"}
                        and not re.fullmatch(r"[-:：\s]+", left)
                        and not re.fullmatch(r"[-:：\s]+", desc)
                    ):
                        name = re.split(r"[，,（(\s]", left, maxsplit=1)[0].strip()
                        detail = left[len(name) :].strip(" ，,")
                        if name:
                            bios[name] = "；".join(x for x in (detail, desc) if x)[:200]
                continue
            m = _DIALOGUE.match(s)
            if m and m.group(1).strip() and m.group(1).strip() not in _NON_SPEAKER:
                bios[m.group(1).strip()] = m.group(2).strip()[:200]
                continue
            # 下一节 Markdown 标题明确结束人物表。
            if re.match(r"^#{1,6}\s+", s):
                in_bio = False
                continue
            in_bio = False
    return bios


def parse_script_full(text: str) -> FullParse:
    """把全本剧本文本按「第N集」切成多集草稿。

    没有集标题时退化为单集（与 parse_script_text 等价）。
    """
    fp = FullParse()
    if not text or not text.strip():
        fp.warnings.append("文本为空")
        return fp

    raw = text.replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "")
    lines = [ln.rstrip() for ln in raw.split("\n")]
    bios = _scan_bios(lines)

    # ---- 剧名：第一个合格短行 ----
    for ln in lines[:6]:
        s = ln.strip()
        if not s:
            continue
        if _is_title_candidate(s):
            fp.title = _clean_markdown_text(s)[:64]
        break

    # ---- 全剧梗概：「故事梗概：」起，后续连续行并入，到集头/场头/小传/对话行为止 ----
    for i, ln in enumerate(lines[:60]):
        m = _LOGLINE_FULL.match(ln.strip())
        if m:
            parts = [m.group(1).strip()]
            j = i + 1
            while j < len(lines):
                nxt = lines[j].strip()
                if (
                    not nxt
                    or _EPISODE_HEAD.match(nxt)
                    or _SCENE_HEAD.match(nxt)
                    or _IE_HEAD.match(nxt)
                    or _SKILL_SCENE_HEAD.match(nxt)
                    or _BIO_HEAD.match(nxt)
                    or _CAST_LINE.match(nxt)
                    or _DIALOGUE.match(nxt)
                ):
                    break
                parts.append(nxt)
                j += 1
            logline = " ".join(x for x in parts if x)
            # 剥掉「本剧共 12 集」这类排印信息
            logline = re.sub(r"本剧共\s*\d+\s*集[。.]?", "", logline).strip()
            fp.logline = logline[:2000]
            break

    # 没有显式「故事梗概：」时，取剧名后的首个普通叙事段作为全剧故事。
    # 加粗规格行、影像方向、免责声明和 Markdown 表格都不会进入梗概。
    if not fp.logline:
        for ln in lines[:60]:
            s = ln.strip()
            if not s or s.startswith("#") or s.startswith("|") or _RULE_LINE.match(s):
                continue
            if s.startswith("**") or re.match(r"^(?:影像方向|阅读说明|创作说明)\s*[：:]", s):
                continue
            if _EPISODE_HEAD.match(s) or _BIO_HEAD.match(s):
                break
            clean = _clean_markdown_text(s)
            if clean != fp.title and 20 <= len(clean) <= 500:
                fp.logline = clean[:2000]
                break

    # ---- 按集头切行 ----
    segs: list[tuple[int, str, list[str]]] = []  # (文本集号, 集标题后缀, 行)
    cur_no: int | None = None
    cur_rest = ""
    cur: list[str] = []
    preamble: list[str] = []
    for ln in lines:
        s = ln.strip()
        if cur_no is not None and _SERIES_END.match(s):
            segs.append((cur_no, cur_rest, cur))
            cur_no = None
            cur = []
            break
        m = _EPISODE_HEAD.match(s)
        if m:
            if cur_no is not None:
                segs.append((cur_no, cur_rest, cur))
            else:
                preamble = cur
            cur_no = _cn_num(m.group(1)) or 0
            cur_rest = m.group(2).strip()
            cur = []
            continue
        cur.append(ln)
    if cur_no is not None:
        segs.append((cur_no, cur_rest, cur))

    if not segs:
        # 单集模式（无集标题）——与旧行为一致
        parsed = parse_script_text(text)
        fp.episodes = [
            EpisodeDraft(1, parsed.title or fp.title, parsed.logline or fp.logline, parsed)
        ]
        fp.warnings.extend(parsed.warnings)
        return fp

    # 有明确集头时，首集前内容统一属于全剧前言（剧名、梗概、人物表、规则说明）。
    # 绝不能把未识别的前言兜底塞入第 1 集，否则会生成数百秒的伪正文。
    body_lines: list[str] = []
    if any(ln.strip() for ln in preamble):
        fp.warnings.append("已识别首集前的全剧资料，未并入第 1 集正文")

    nos = [no for no, _, _ in segs]
    if nos != list(range(1, len(nos) + 1)):
        fp.warnings.append(f"集号不连续（{nos[0]}…{nos[-1]}），已按出现顺序重排为 1–{len(nos)}")

    for idx, (_no, rest, buf) in enumerate(segs, 1):
        buf_text = "\n".join((body_lines if idx == 1 else []) + buf)
        parsed = parse_script_text(buf_text)
        title = _clean_markdown_text(rest) or parsed.title or f"第 {idx} 集"
        # 全剧人物小传合并进每一集 cast（阅读页聚合时按名字取 desc 并集）
        cast_by_name = {c["name"]: c for c in parsed.cast}
        for nm, desc in bios.items():
            if nm in cast_by_name:
                if desc and not cast_by_name[nm].get("desc"):
                    cast_by_name[nm]["desc"] = desc
            else:
                parsed.cast.append(
                    {"name": nm, "role": "", "desc": desc, "mentions": 0, "sample_lines": []}
                )
        fp.episodes.append(EpisodeDraft(idx, title[:128], parsed.logline, parsed))
        fp.warnings.extend(parsed.warnings)

    return fp


def full_to_dict(fp: FullParse) -> dict[str, Any]:
    """全本解析 → 前端预览结构（顶层 cast/props 是全剧汇总，episodes 里是逐集）。"""
    episodes: list[dict[str, Any]] = []
    all_cast: dict[str, dict[str, Any]] = {}
    all_props: dict[str, dict[str, Any]] = {}
    total_scenes = total_beats = 0
    total_est = 0.0
    for e in fp.episodes:
        d = result_to_dict(e.parsed)
        d["episode_no"] = e.episode_no
        d["title"] = e.title
        d["logline"] = e.logline
        episodes.append(d)
        for c in e.parsed.cast:
            ex = all_cast.get(c["name"])
            if ex is None:
                all_cast[c["name"]] = dict(c)
            else:
                ex["mentions"] += c.get("mentions", 0)
                if c.get("desc") and not ex.get("desc"):
                    ex["desc"] = c["desc"]
        for p in e.parsed.props:
            all_props.setdefault(p["name"], dict(p))
        st = d["stats"]
        total_scenes += st["scenes"]
        total_beats += st["beats"]
        total_est += st["est_seconds"]

    return {
        "mode": "multi" if len(fp.episodes) > 1 else "single",
        "title": fp.title,
        "logline": fp.logline,
        "episodes": episodes,
        "cast": sorted(all_cast.values(), key=lambda c: -c.get("mentions", 0)),
        "props": list(all_props.values()),
        "warnings": fp.warnings,
        "stats": {
            "episodes": len(fp.episodes),
            "scenes": total_scenes,
            "beats": total_beats,
            "cast": len(all_cast),
            "props_high": sum(1 for p in all_props.values() if p.get("confidence") == "high"),
            "props_candidate": sum(
                1 for p in all_props.values() if p.get("confidence") == "candidate"
            ),
            "est_seconds": round(total_est, 1),
        },
    }
