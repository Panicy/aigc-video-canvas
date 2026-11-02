"""剧本正文生成：技能驱动的**唯一实现**。

为什么要有这个服务：
早先写剧本有两条路，各写各的：

- 路径 A（智能体对话）走 `agent_service.chat_stream`，装技能包、带 27 个工具，
  技能规格由 `read_skill_file` 按需读 —— 但 `save_script` 落库前要过解析器，
  而解析器当时压根认不出技能 §6.7 的剧本格式，写出来的稿子全糊。
- 路径 B（剧本页「重写全部正文」）直接后端调 LLM，用一份**手写的**系统提示词，
  不读技能、不带工具、不认用户选的大脑模型。

两条路各写一份提示词 → 规格会漂移，改一处忘另一处。

现在两条路都走这里：
1. 提示词从 `sd-script-engine` 技能的原文切出来（§6.7 专业剧本模板 + 台词行格式规范
   + 台词拟人化 + 分集规划），**不另立标准** —— 技能是权威，代码只负责把原文喂进去。
2. 时长校验与重写逻辑只有一份（`write_episode`）。
3. 大脑模型由调用方指定（`model`），用户在界面上选哪个就用哪个。
4. 落库走同一个 service（`persist_episode`），解析器已经认得技能格式了。

原则沿用 `subject_prompt_service` 的做法：**模板是权威，代码只负责把模板原文喂进去 +
把占位符填上**。不在这里另立字数、版式、风格标准 —— 那是技能的事。
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from app.config import settings
from app.logging import get_logger

log = get_logger(__name__)

# 写剧本的技能。skill-engine 是总控，具体规格在 sd-script-engine 里。
SKILL_NAME = "sd-script-engine"

# 每份技能参考文件里取哪几节：文件 → (小节标题, 截断标记)
# 挑这几节的理由：
# - §6.7 专业剧本模板：干净的剧本长什么样、场头怎么写、哪些字段不进正文
# - §6.7 台词行格式规范：唯一合法的台词格式（防止「人物：」被当成一个真角色）
# - §6.8 台词与人物表达：台词的质量要求
# - dialogue-naturalization 〇/三/七：称呼系统、撒碎屑四法、边界禁令
# - episode-planning 七·五：平台节奏矩阵与时长层级（跟平台的秒数口径对齐）
#
# 截断标记的用处：§6.7 后面那一大堆 YAML 审稿合同（SCRIPT_SET_MANIFEST /
# quality_gates）跟「怎么写一集剧本」没关系，不截的话光它就吃掉一半预算。
_SECTIONS: dict[str, list[tuple[str, str]]] = {
    "references/six-stage-pipeline.md": [
        # §6.7 已经包含了「台词行格式规范」子节（它在 6.7 与 B 标记之间），
        # 别再单独列一遍 —— 列了就是同一段话贴两遍，白占预算。
        ("### 6.7 专业剧本模板", "**B. 主编审稿层**"),
        ("### 6.8 台词与人物表达", ""),
    ],
    "references/dialogue-naturalization.md": [
        ("### 0.4 三条总则", ""),
        ("## 三、 「撒碎屑」四法", ""),
        ("## 七、 边界与禁令", ""),
    ],
    "references/episode-planning.md": [
        ("## 七·五、平台节奏矩阵与节奏档位", ""),
    ],
}

# 单节上限：整节太长会把提示词撑爆（剧本体最大的一节 10K）
MAX_SECTION_CHARS = 5200
# 整份提示词里技能原文的总上限
MAX_BRIEF_CHARS = 16000

# 技能正文里出现的 Markdown 标题，在喂给模型前要降级成普通标签 ——
# 模型看到「### 6.7 专业剧本模板」会以为自己在读文档而不是在写剧本
_HEADING_LINE = re.compile(r"^\s*#{1,6}\s+", re.M)

# 时长口径：台词字/秒 + 动作拍秒数
# 必须跟 script_parser 的估算一致，否则「按 X 秒写」写出来的东西前端算出来对不上。
DIALOGUE_CHARS_PER_SEC = 4.5
# 动作段落每句的秒数（script_parser._est_action_seconds 是 len/6、最低 2 秒，
# 一句简短的动作描写大约 2~3 秒，这里取 2.5 做保守预留）
ACTION_SECONDS = 2.5
# 3~5 场、每场 1~2 个动作段落 → 大约 6 个动作拍，先给它们留出时间
ACTION_BEATS_EST = 6

# “约 X 秒”的平台验收口径。创作规则仍由技能决定；这里仅判断产物是否满足
# 项目设置的时长目标。上下限并不对称：90 秒项目按 60~110 秒验收。
DURATION_MIN_RATIO = 2 / 3
DURATION_MAX_RATIO = 11 / 9

# 同一份技能原文喂给模型要 20 秒上下，40 集各喂一次太慢 —— 切一次缓存住
_BRIEF_CACHE: tuple[str, str] | None = None


def skill_dir() -> Path:
    """技能包落地目录。和 subject_prompt_service 用同一个来源。"""
    return Path(settings.skills_root) / SKILL_NAME


def _section_cut(text: str, level: int) -> int:
    """找出下一个同级或更高级标题的偏移（相对 text 开头）。

    **必须跳过代码围栏**：技能 §6.7 的示例模板整段包在 ```markdown 里，
    里面有 `# 第001集｜工作标题`、`## EP001-SC01｜…` 这些井号行 ——
    它们是模板内容，不是章节边界。不跳过的话 §6.7 会被切成 149 字符，
    真正的格式规范全丢。
    """
    in_fence = False
    for m in re.finditer(r"```[a-zA-Z]*|\n(#{1,6})\s", text):
        tok = m.group(0)
        if tok.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if len(m.group(1)) <= level:
            return m.start()
    return len(text)


def _slice_section(text: str, heading: str, limit: int = MAX_SECTION_CHARS, until: str = "") -> str:
    """按标题取一节：截到下一个同级或更高级标题为止（子标题包含在内）。

    `until` 给一个标记串，在它之前截断 —— §6.7 后面那一大堆 YAML 审稿合同
    （SCRIPT_SET_MANIFEST / quality_gates）跟「怎么写一集剧本」没关系，
    不截的话光它就吃掉一半预算，真正要看的示例模板反而被挤掉。
    """
    idx = text.find(heading)
    if idx < 0:
        return ""
    # 把标题整行带上 —— 模型看到「§6.7 专业剧本模板」才知道这段是什么。
    # 标题可能比 heading 长（「### 6.7 专业剧本模板」是
    # 「### 6.7 专业剧本模板：双层交付（professional-script-template）」的前缀），
    # 所以要取到行尾，否则会剩个「：双层交付（…）」的碎尾巴。
    line_end = text.find("\n", idx)
    line_end = len(text) if line_end < 0 else line_end
    head_line = text[idx:line_end].strip()
    level = len(heading) - len(heading.lstrip("#"))
    rest = text[line_end:]
    body = rest[: _section_cut(rest, level)]
    if until:
        u = body.find(until)
        if u > 0:
            body = body[:u]
    return (head_line + body).strip()[:limit]


def _clean_markdown(text: str) -> str:
    """把标题行降级成普通标签，清掉代码围栏标记，留下可读的正文。

    标题不能直接删 —— 「§6.7 专业剧本模板」这段标题本身就在告诉模型
    「接下来这段是格式规范」，删了模型就不知道该按哪套标准写。
    但也不能保留 Markdown 的 `#` 记号：模型看到 `#` 容易以为要输出 Markdown。

    **围栏内要区别对待**：技能 §6.7 的示例模板整段包在 ```markdown 里，
    里面的 `# 第001集｜工作标题`、`## EP001-SC01｜…` 是**模板内容**
    （模型照抄的就是这几行），不是章节标题 —— 把它们的井号剥掉，
    模型照着抄出来的东西解析器就认不出来了。

    代码围栏标记本身必须去掉：模型看到 ```markdown 会以为要输出代码块。
    """
    out: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            # 围栏内原样保留 —— 这是给模型照抄的模板
            out.append(line)
            continue
        out.append(re.sub(r"^\s*#{1,6}\s+", "", line))
    t = "\n".join(out)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def build_brief() -> str:
    """拼技能原文；技能没装 / 文件缺失就返回空串（调用方走兜底）。"""
    global _BRIEF_CACHE
    if _BRIEF_CACHE is not None:
        return _BRIEF_CACHE[0]

    root = skill_dir()
    if not root.exists():
        log.warning("技能 %s 不在 %s，写剧本将走兜底提示词", SKILL_NAME, root)
        _BRIEF_CACHE = ("", "技能包不存在")
        return ""

    parts: list[str] = []
    for rel, headings in _SECTIONS.items():
        path = root / rel
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            log.warning("读技能文件失败 %s: %s", path, exc)
            continue
        chunks: list[str] = []
        for h, until in headings:
            chunk = _slice_section(text, h, until=until)
            if chunk:
                chunks.append(chunk)
        if not chunks:
            continue
        parts.append(_clean_markdown("\n\n".join(chunks)))

    brief = "\n\n".join(parts)[:MAX_BRIEF_CHARS]
    _BRIEF_CACHE = (brief, "")
    log.info("技能原文已就绪：%s 字符", len(brief))
    return brief


def target_chars_for(target_duration_s: int) -> int:
    """目标时长 → 台词字数。

    把「X 秒」翻译成模型能照做的字数：台词按 4.5 字/秒，
    先给 6 个动作拍预留时间，剩下的额度都给台词。
    """
    return max(
        120,
        int((target_duration_s - ACTION_BEATS_EST * ACTION_SECONDS) * DIALOGUE_CHARS_PER_SEC),
    )


def duration_bounds(target_duration_s: int) -> tuple[int, int]:
    """返回项目目标时长的可接受区间（含端点）。"""
    if target_duration_s <= 0:
        return (0, 0)
    return (
        max(1, int(round(target_duration_s * DURATION_MIN_RATIO))),
        max(1, int(round(target_duration_s * DURATION_MAX_RATIO))),
    )


def quality_report_from_metrics(
    *,
    est_seconds: int,
    target_duration_s: int,
    scene_count: int = 0,
    beat_count: int = 0,
    dialogue_chars: int = 0,
) -> dict[str, Any]:
    """统一的正文验收报告，供批量生成、智能体和人工编辑共同使用。"""
    lo, hi = duration_bounds(target_duration_s)
    issues: list[dict[str, Any]] = []
    if scene_count <= 0 or beat_count <= 0 or est_seconds <= 0:
        issues.append(
            {
                "code": "script_empty_or_unparsed",
                "message": "没有识别到完整场次与节拍，请检查剧本格式",
            }
        )
    elif target_duration_s > 0 and est_seconds < lo:
        issues.append(
            {
                "code": "duration_too_short",
                "message": f"预估 {est_seconds} 秒，目标约 {target_duration_s} 秒（合格 {lo}~{hi} 秒）",
            }
        )
    elif target_duration_s > 0 and est_seconds > hi:
        issues.append(
            {
                "code": "duration_too_long",
                "message": f"预估 {est_seconds} 秒，目标约 {target_duration_s} 秒（合格 {lo}~{hi} 秒）",
            }
        )
    return {
        "ok": not issues,
        "status": "ready" if not issues else "needs_revision",
        "est_seconds": est_seconds,
        "target_seconds": target_duration_s,
        "min_seconds": lo,
        "max_seconds": hi,
        "scene_count": scene_count,
        "beat_count": beat_count,
        "dialogue_chars": dialogue_chars,
        "issues": issues,
    }


def evaluate_script(text: str, target_duration_s: int) -> dict[str, Any]:
    """解析剧本文本并按统一口径验收。"""
    from app.domain import script_parser

    try:
        fp = script_parser.parse_script_full(text)
    except Exception:  # noqa: BLE001
        fp = None
    if not fp or not fp.episodes:
        return quality_report_from_metrics(
            est_seconds=0,
            target_duration_s=target_duration_s,
        )
    parsed = script_parser.result_to_dict(fp.episodes[0].parsed)
    scenes = [x for x in (parsed.get("scenes") or []) if isinstance(x, dict)]
    beats = [b for sc in scenes for b in (sc.get("beats") or []) if isinstance(b, dict)]
    est = sum(int(b.get("est_seconds") or 0) for b in beats)
    dialogue_chars = sum(
        len(str(b.get("dialogue") or "")) for b in beats if b.get("kind") == "dialogue"
    )
    return quality_report_from_metrics(
        est_seconds=est,
        target_duration_s=target_duration_s,
        scene_count=len(scenes),
        beat_count=len(beats),
        dialogue_chars=dialogue_chars,
    )


def build_system_prompt(target_duration_s: int, brief: str) -> str:
    """系统提示词 = 技能原文 + 平台的时长口径。

    技能原文是主体（决定「写得像不像这个套件的剧本」），
    时长口径是平台追加的硬约束（技能不知道平台要 90 秒一集）。
    """
    lo, hi = duration_bounds(target_duration_s)
    parts = [
        "你是短剧编剧。只输出一集可表演的剧本正文，不要解释、总结、审核报告或代码块。",
        "剧本格式、人物表达与台词写法以随后提供的技能原文为唯一创作规格。",
    ]
    if brief:
        parts += [
            "",
            "# 写作规格（来自技能原文，必须遵守）",
            brief,
        ]
    parts += [
        "",
        "# 项目执行约束",
        f"1) 本集目标约 {target_duration_s} 秒；平台验收范围为 {lo}~{hi} 秒。",
        "2) 时长由台词、动作和停顿的真实内容量构成；不要拉长句子、堆空动作或删掉必要因果来凑时长。",
        "3) 保持分集大纲的事件、人物关系和结尾钩子；台词须口语化、可表演。",
        "4) 不写镜头说明；VO/OS 仅在上游设定需要时使用，并按技能通道标注。",
    ]
    return "\n".join(parts)


def estimate_seconds(text: str) -> int:
    """粗估一集多长：解析成场/拍后把每个节拍的 est_seconds 加起来。

    模型不一定听话（要求 90 秒也会写出 160 秒），生成后拿这个数把关。
    """
    from app.domain import script_parser

    try:
        fp = script_parser.parse_script_full(text)
    except Exception:  # noqa: BLE001
        return 0
    if not fp.episodes:
        return 0
    parsed = script_parser.result_to_dict(fp.episodes[0].parsed)
    return sum(
        int(b.get("est_seconds") or 0)
        for sc in (parsed.get("scenes") or [])
        for b in (sc.get("beats") or [])
    )


def count_dialogue_chars(text: str) -> int:
    """数一集里台词的总字数。

    只算「角色：台词」那几行 —— 动作段落按秒算，不按字算。
    重试提示词要用它告诉模型「多写/少写多少字」，所以口径必须跟估算一致。
    """
    from app.domain import script_parser

    try:
        fp = script_parser.parse_script_full(text)
    except Exception:  # noqa: BLE001
        return 0
    if not fp.episodes:
        return 0
    parsed = script_parser.result_to_dict(fp.episodes[0].parsed)
    return sum(
        len(b.get("dialogue") or "")
        for sc in (parsed.get("scenes") or [])
        for b in (sc.get("beats") or [])
        if b.get("kind") == "dialogue"
    )


def _retry_prompt(
    *,
    previous_text: str,
    est: int,
    target_duration_s: int,
) -> str:
    """时长不合格时的重试提示词。

    关键是给**实测差值**：只说「太短了」模型听不懂，说「上一版 74 字，
    差 263 字，大约再多写 9 句」它才知道往哪改。
    """
    lo, hi = duration_bounds(target_duration_s)
    target_chars = target_chars_for(target_duration_s)
    report = evaluate_script(previous_text, target_duration_s)
    previous_beats = int(report.get("beat_count") or 0)
    dialogue_chars = count_dialogue_chars(previous_text)
    # 修订稿不直接瞄准宽门禁的下沿，否则模型稍一多删就会
    # 从“过长”摆到“过短”。要求它落在中心窄带，再由平台用 lo~hi 验收。
    aim_lo = target_duration_s
    aim_hi = min(hi, max(aim_lo, round(target_duration_s * 1.05)))
    min_beats = max(8, round(aim_lo / 4.5))
    max_beats = max(min_beats + 4, round(aim_hi / 3))
    base_min_chars, base_max_chars = _output_char_bounds(target_duration_s)
    if est > 0:
        ideal_chars = round(len(previous_text) * target_duration_s / est)
        min_output_chars = min(
            base_max_chars - 120,
            max(500, round(ideal_chars * 0.85)),
        )
        max_output_chars = min(
            base_max_chars,
            max(min_output_chars + 120, round(ideal_chars * 1.15)),
        )
    else:
        min_output_chars, max_output_chars = base_min_chars, base_max_chars
    revising_short = est < lo
    revision_head = (
        f"把下面这版正文{'扩写' if revising_short else '剪辑'}为 {aim_lo}~{aim_hi} 秒的完整单集，"
        f"平台最终验收范围是 {lo}~{hi} 秒，不得贴着下限写。"
        f"成稿限 2~3 场、{min_beats}~{max_beats} 个总节拍、台词约 {target_chars} 字。"
        f"整份输出控制在 {min_output_chars}~{max_output_chars} 个字符。"
        "每个节拍只保留一个动作或一句台词；动作句不超过 30 字。"
        "保留开场、核心因果、人物关系、关键证据和结尾钩子。"
        "只输出修订后的完整剧本，不要解释、总结或审核报告。\n\n"
        "【待修订正文】\n"
        + previous_text
        + "\n\n【实测结果】\n"
    )
    if est > hi:
        keep_ratio = max(25, min(95, round(target_duration_s / est * 100)))
        remove_beats = max(0, previous_beats - max_beats)
        return (
            revision_head
            + f"上一版预估 {est} 秒、{previous_beats} 个节拍、台词 {dialogue_chars} 字，"
            f"超出 {lo}~{hi} 秒范围。"
            f"保留约 {keep_ratio}% 的有效内容，必须删减重复信息，"
            + (f"至少删除 {remove_beats} 个节拍，" if remove_beats else "")
            + f"但成稿预估不得低于 {aim_lo} 秒。"
        )
    return (
        revision_head
        + f"上一版预估 {est} 秒、{previous_beats} 个节拍、台词 {dialogue_chars} 字，"
        f"低于 {lo}~{hi} 秒范围。不得删除或缩短已有有效节拍；"
        f"新增 {max(2, (aim_lo - est + 2) // 3)}~"
        f"{max(4, (aim_lo - est + 2) // 3 + 3)} 个能推进因果的动作、对话或反应节拍，"
        "补足开场压力、冲突升级与结尾钩子，不要机械拉长原句。"
    )


def _extreme_retry_prompt(
    *,
    original_prompt: str,
    est: int,
    target_duration_s: int,
) -> str:
    """偏差过大时舍弃坏稿，避免模型继续模仿数分钟的文本。"""
    lo, hi = duration_bounds(target_duration_s)
    return (
        original_prompt
        + "\n\n【上一版作废】\n"
        + f"上一版预估 {est} 秒，与 {lo}~{hi} 秒门禁偏差过大。"
        "不得续写、复述或模仿上一版；只根据分集大纲从零重写一份完整正文。"
        "严格遵守上面的场次、节拍、字符和时长上限，达到上限立即结束。"
    )


def _output_char_bounds(target_duration_s: int) -> tuple[int, int]:
    """给模型一个比 token 更直观的整稿字符预算。

    已落库的 60~110 秒合格稿通常只有 570~770 个字符；旧预算允许接近
    5000 token，Spark 很容易一路写到 160~270 秒。这里给场头和格式留余量，
    但明确封住继续发散的空间。
    """
    return (
        max(360, int(target_duration_s * 8)),
        max(600, int(target_duration_s * 14)),
    )


def _script_max_tokens(target_duration_s: int) -> int:
    """首版只留一集正文所需输出量，避免模型把 90 秒写成数分钟。"""
    return max(1200, min(4200, int(target_duration_s * 20)))


def _revision_max_tokens(target_duration_s: int) -> int:
    """修订稿应比首版更短；当前可选模型均使用无思考正文通道。"""
    return max(1100, min(3600, int(target_duration_s * 17)))


def _revision_system_prompt(*, expand: bool = False) -> str:
    """修订轮只做定向剪辑或扩写，不重复投喂整份技能原文。"""
    if expand:
        return (
            "你是短剧剧本扩写师。严格保留输入剧本全部有效事件与台词，不得删减或缩写。"
            "只新增能推进因果、冲突或人物反应的节拍来补足指定时长，"
            "绝对不得超过用户给出的总节拍数和字符上限，保持原有专业剧本格式。"
            "只输出完整剧本正文；不要输出思考过程、说明、代码块或验收报告。"
        )
    return (
        "你是短剧剧本剪辑师。严格保留输入剧本的核心事件与人物，不新增支线。"
        "删除重复问答、重复动作和无效解释来压缩到指定时长，保持原有专业剧本格式。"
        "只输出完整剧本正文；不要输出思考过程、说明、代码块或验收报告。"
    )


def _script_generation_extra_body(client: Any) -> dict[str, Any] | None:
    """Spark 写正文时关闭深度思考，避免额度全消耗在 reasoning_content。

    这是讯飞 OpenAI 兼容接口的专有字段，所以只对 Spark 发送；
    DeepSeek 及其他兼容模型保持标准请求体。
    """
    model_name = str(getattr(client, "model", "") or "").lower()
    if model_name.startswith("spark-"):
        return {"thinking": {"type": "disabled"}}
    return None


async def write_episode(
    session: Any,
    *,
    model: str | None,
    episode_no: int,
    total_episodes: int,
    target_duration_s: int,
    brief: str,
    outline: str = "",
    hint: tuple[str, str] | None = None,
    continuity_context: str = "",
    system_prompt: str | None = None,
    existing_text: str = "",
    operation: str = "generate",
    max_versions: int = 3,
) -> tuple[str, str]:
    """写一集正文。返回 (正文, 错误信息)。

    模型不一定听话：要求 90 秒也会写出 160 秒或 50 秒，生成后量一下，偏了就重写一次。
    重试提示词带实测差值，让模型知道往哪改。
    """
    from app.domain.services import agent_service

    if system_prompt is None:
        system_prompt = build_system_prompt(target_duration_s, brief or build_brief())

    client = await agent_service._client_for(session, model)

    hint_line = f"本集大纲：第{episode_no}集《{hint[0]}》｜{hint[1]}\n" if hint else ""
    lo, hi = duration_bounds(target_duration_s)
    target_chars = target_chars_for(target_duration_s)
    min_beats = max(8, round(lo / 4.5))
    max_beats = max(min_beats + 4, round(hi / 3))
    min_output_chars, max_output_chars = _output_char_bounds(target_duration_s)
    duration_line = (
        f"这一集目标约 {target_duration_s} 秒，生成后必须落在 {lo}~{hi} 秒验收范围。"
        f"成稿限 2~3 场、总计 {min_beats}~{max_beats} 个节拍、台词约 {target_chars} 字；"
        f"整份输出控制在 {min_output_chars}~{max_output_chars} 个字符；"
        "每个节拍只写一个动作或一句台词，动作句不超过 30 字。"
        "不要用长篇解释、重复问答或重复动作填时长。\n"
    )
    user_prompt = (
        (f"分集大纲：\n{outline}\n\n" if outline else "")
        + hint_line
        + (
            "相邻集连续性参考（只用于承接人物状态和因果，不得把相邻集正文写进本集）：\n"
            + continuity_context
            + "\n"
            if continuity_context.strip()
            else ""
        )
        + duration_line
        + (
            "下面是待完善的现有正文。保留其中有效的事件、人物关系、关键信息与结尾，"
            "只修复时长和结构问题；输出完整的新正文，不要解释修改过程：\n\n"
            + existing_text
            + "\n\n"
            if operation == "improve" and existing_text.strip()
            else ""
        )
        + f"现在只写第 {episode_no} 集（共 {total_episodes} 集）。开头必须写「第{episode_no}集 集标题」。"
    )

    last = ""
    last_text = ""
    best_text = ""        # 最接近目标的一版（模型死活不守规矩时兜底用）
    best_score = None     # 预估时长与目标的差，越小越好
    prompt = user_prompt
    # 三版上限：第一版创作，后两版只做定向时长修订。过去整包非流式重写，
    # 一集最坏会卡数分钟；现在改为流式，持续有增量就继续，只有长时间无数据才超时。
    # 首轮负责创作，后两轮只做轻量时长剪辑。Spark 关闭深度思考后
    # 修订轮通常十几秒，第三轮只在前两版仍未过门禁时发生。
    version_limit = max(1, min(int(max_versions), 3))
    previous_est = 0
    for attempt in range(version_limit):
        chunks: list[str] = []
        attempt_started_at = time.monotonic()
        try:
            active_system_prompt = (
                system_prompt
                if attempt == 0
                else _revision_system_prompt(expand=previous_est < lo)
            )
            async for event in client.stream(
                [{"role": "system", "content": active_system_prompt}, {"role": "user", "content": prompt}],
                temperature=0.35 if attempt == 0 else 0.1,
                max_tokens=(
                    _script_max_tokens(target_duration_s)
                    if attempt == 0
                    else _revision_max_tokens(target_duration_s)
                ),
                timeout_s=max(120, settings.llm_timeout_s),
                label=f"生成第{episode_no}集正文 · 第{attempt + 1}版",
                extra_body=_script_generation_extra_body(client),
            ):
                if event.kind == "text":
                    chunks.append(event.text)
            text = "".join(chunks).strip()
            last_text = text
            report = evaluate_script(text, target_duration_s)
            est = int(report["est_seconds"])
            previous_est = est
            score = abs(est - target_duration_s) if est else 10**9
            if best_score is None or score < best_score:
                best_score = score
                best_text = text
            if report["ok"]:
                log.info(
                    "写剧本：第 %s 集第 %s/%s 版验收通过（%ss），本版耗时 %.1fs",
                    episode_no,
                    attempt + 1,
                    version_limit,
                    est,
                    time.monotonic() - attempt_started_at,
                )
                return text, ""
            log.info(
                "写剧本：第 %s 集第 %s/%s 版验收不通过（%ss，合格 %s~%ss），本版耗时 %.1fs，%s",
                episode_no, attempt + 1, version_limit, est, lo, hi,
                time.monotonic() - attempt_started_at,
                "重写" if attempt + 1 < version_limit else "停止本轮",
            )
            if est > hi * 2 or (0 < est < lo * 0.7):
                prompt = _extreme_retry_prompt(
                    original_prompt=user_prompt,
                    est=est,
                    target_duration_s=target_duration_s,
                )
            else:
                prompt = _retry_prompt(
                    previous_text=text,
                    est=est,
                    target_duration_s=target_duration_s,
                )
            continue
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
            # 流式连接在尾部断开时，已收到的正文仍可能完整。先保留并验收，
            # 避免仅因最后一个 SSE 包丢失就整集作废。
            partial = "".join(chunks).strip()
            if partial:
                last_text = partial
                report = evaluate_script(partial, target_duration_s)
                est = int(report["est_seconds"])
                score = abs(est - target_duration_s) if est else 10**9
                if best_score is None or score < best_score:
                    best_score = score
                    best_text = partial
                if report["ok"]:
                    return partial, ""
            log.warning(
                "写剧本：第 %s 集生成失败（本版耗时 %.1fs）%s",
                episode_no,
                time.monotonic() - attempt_started_at,
                exc,
            )
    # 项目时长是生产门禁。全部版本都没过时保留大纲状态，避免过长正文
    # 被当成已有产物继续流入资产和分镜。返回实测问题供日志与重试使用。
    if best_text:
        report = evaluate_script(best_text, target_duration_s)
        reason = "；".join(x["message"] for x in report["issues"])
        return "", "；".join(
            filter(
                None,
                [
                    reason,
                    f"{version_limit} 版均未通过时长门禁，已拒绝落库；请重试本集或切换模型",
                ],
            )
        )
    return last_text, last


def render_episode_text(episode: Any) -> str:
    """把结构化分集还原为可交给“完善正文”模型的文本。"""
    lines = [f"第{episode.episode_no}集 {episode.title or f'第{episode.episode_no}集'}"]
    for scene in episode.scenes:
        source_start_s = int(getattr(scene, "source_start_s", 0) or 0)
        source_end_s = int(getattr(scene, "source_end_s", 0) or 0)
        source_range = (
            f"（{source_start_s}—{source_end_s}秒）"
            if source_end_s > source_start_s
            else ""
        )
        lines.extend(
            [
                "",
                f"第{scene.scene_no}场：{scene.int_ext or '内景'}·{scene.location or '未命名地点'}·{scene.time_of_day or '日'}{source_range}",
            ]
        )
        for beat in scene.beats:
            if beat.kind == "dialogue" and beat.dialogue:
                speaker = next(
                    (str(x).strip() for x in (beat.characters_json or []) if str(x).strip()),
                    "人物",
                )
                tone = f"（{beat.tone}）" if beat.tone else ""
                lines.append(f"{speaker}{tone}：{beat.dialogue}")
            elif beat.action:
                lines.append(beat.action)
            elif beat.stage_note:
                lines.append(beat.stage_note)
    return "\n".join(lines).strip()


async def persist_episode(
    session: Any,
    *,
    owner_id: str,
    project_id: str,
    text: str,
    episode_no: int,
    target_duration_s: int,
    title: str = "",
    logline: str = "",
    episode_index: int = 0,
) -> dict[str, Any]:
    """把正文解析成结构并落库。路径 A/B 共用这一份。

    `episode_index` 选第几集（文本里写了多集时用）——
    智能体的 save_script 一次可能写好几集，逐集调用本函数时要指明落哪一集。

    返回 {"ok": bool, "episode": dict|None, "error": str, "warnings": list}
    """
    from app.domain import script_parser
    from app.domain.services import script_service

    text = (text or "").strip()
    if len(text) < 10:
        return {"ok": False, "episode": None, "error": "文本太短，至少写 10 个字", "warnings": []}

    fp = script_parser.parse_script_full(text)
    if not fp.episodes:
        return {
            "ok": False,
            "episode": None,
            "error": "没识别到集，检查是否用「第N集 标题」分集、集内用「场N 日/夜 内/外 地点」分场",
            "warnings": list(fp.warnings),
        }

    if episode_index >= len(fp.episodes):
        return {
            "ok": False,
            "episode": None,
            "error": f"文本里只有 {len(fp.episodes)} 集，取不到第 {episode_index + 1} 集",
            "warnings": list(fp.warnings),
        }

    draft = fp.episodes[episode_index]
    parsed = script_parser.result_to_dict(draft.parsed)
    payload = {
        # 集号强制用调用方给的：模型可能把集号写错（写成 EP037 实际是第 3 集）
        "episode_no": episode_no,
        "title": (title or draft.title or f"第{episode_no}集").strip()[:120],
        "logline": logline or draft.logline,
        "target_duration_s": target_duration_s,
        "cast": [c for c in (parsed.get("cast") or []) if isinstance(c, dict)],
        "props": [
            p
            for p in (parsed.get("props") or [])
            if isinstance(p, dict)
            and (p.get("confirmed") or p.get("confidence") == "high")
        ],
        "scenes": [sc for sc in (parsed.get("scenes") or []) if isinstance(sc, dict)],
        # 质量状态在解析后按统一口径决定；不合格稿允许保留，但不能伪装成可下游使用的草稿。
        "status": "draft",
    }
    quality = quality_report_from_metrics(
        est_seconds=sum(
            int(b.get("est_seconds") or 0)
            for sc in payload["scenes"]
            for b in (sc.get("beats") or [])
        ),
        target_duration_s=target_duration_s,
        scene_count=len(payload["scenes"]),
        beat_count=sum(len(sc.get("beats") or []) for sc in payload["scenes"]),
        dialogue_chars=sum(
            len(str(b.get("dialogue") or ""))
            for sc in payload["scenes"]
            for b in (sc.get("beats") or [])
            if b.get("kind") == "dialogue"
        ),
    )
    payload["status"] = "draft" if quality["ok"] else "needs_revision"
    try:
        ep = await script_service.upsert_episode(session, owner_id, project_id, payload)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "episode": None, "error": str(exc)[:300], "warnings": list(fp.warnings)}

    scenes = len(payload["scenes"])
    beats = sum(len(sc.get("beats") or []) for sc in payload["scenes"])
    return {
        "ok": True,
        "episode": {
            "id": ep.id,
            "episode_no": ep.episode_no,
            "title": ep.title,
            "scenes": scenes,
            "beats": beats,
        },
        "error": "",
        "warnings": list(fp.warnings),
        "quality": quality,
    }


__all__ = [
    "ACTION_BEATS_EST",
    "ACTION_SECONDS",
    "DIALOGUE_CHARS_PER_SEC",
    "SKILL_NAME",
    "build_brief",
    "build_system_prompt",
    "count_dialogue_chars",
    "duration_bounds",
    "evaluate_script",
    "estimate_seconds",
    "persist_episode",
    "quality_report_from_metrics",
    "render_episode_text",
    "target_chars_for",
    "write_episode",
]
