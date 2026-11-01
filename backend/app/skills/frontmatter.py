"""解析 SKILL.md 的 YAML frontmatter。

真实的技能文件并不规范：
- `description` 常常是几千字、内含中文冒号与括号
- 有的字段带引号、有的不带
- 偶尔整段 YAML 根本 parse 不了（引号没闭合）

所以先走 yaml.safe_load，失败再退回逐行解析。**宁可少解出几个字段，
也不能因为一个技能写得不规范就装不上。**
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

import yaml

_FRONTMATTER_RE = re.compile(r"\A\ufeff?---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)
_KV_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$")

# frontmatter 里这几个字段是要进上下文索引的，其余原样保留在 manifest
KNOWN_KEYS = (
    "name",
    "version",
    "display_name",
    "display_name_en",
    "description",
    "description_en",
    "agent_created",
)


class SkillParseError(ValueError):
    """SKILL.md 不合规。带中文原因，直接给用户看。"""


@dataclass(slots=True)
class ParsedSkill:
    frontmatter: dict[str, Any]
    body: str
    name: str
    version: str
    display_name: str
    description: str
    # 正文 sha256，用于判断内容是否变过
    content_hash: str = ""
    warnings: list[str] = field(default_factory=list)


def _strip_quotes(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def _fallback_parse(block: str) -> dict[str, Any]:
    """逐行兜底。只处理 `key: value`，多行值靠缩进续行。"""
    out: dict[str, Any] = {}
    key: str | None = None
    buf: list[str] = []

    def flush() -> None:
        nonlocal key, buf
        if key is not None:
            out[key] = _strip_quotes("\n".join(buf).strip())
        key, buf = None, []

    for raw in block.splitlines():
        if not raw.strip():
            if key is not None:
                buf.append("")
            continue
        # 缩进行 = 上一个 key 的续行
        if raw[:1] in (" ", "\t") and key is not None:
            buf.append(raw.strip())
            continue
        m = _KV_RE.match(raw)
        if m:
            flush()
            key = m.group(1)
            buf = [m.group(2)]
        elif key is not None:
            buf.append(raw.strip())
    flush()
    return out


def parse_skill_md(text: str) -> ParsedSkill:
    if not text.strip():
        raise SkillParseError("SKILL.md 是空的")

    m = _FRONTMATTER_RE.match(text)
    if not m:
        raise SkillParseError(
            "SKILL.md 缺少 frontmatter —— 文件必须以 --- 开头，"
            "在第二行写 name/description，再用 --- 结束"
        )

    block = m.group(1)
    body = text[m.end() :]
    warnings: list[str] = []

    try:
        loaded = yaml.safe_load(block)
        if not isinstance(loaded, dict):
            raise ValueError("frontmatter 不是键值对")
        fm = {str(k): v for k, v in loaded.items()}
    except Exception as exc:  # noqa: BLE001
        fm = _fallback_parse(block)
        warnings.append(f"frontmatter YAML 解析失败（{type(exc).__name__}），已按逐行方式降级读取")

    name = str(fm.get("name") or "").strip()
    if not name:
        # 没有 name 时用第一个一级标题兜底，再不行就报错
        h1 = re.search(r"^#\s+(.+)$", body, re.M)
        if h1:
            name = h1.group(1).strip()
            warnings.append("frontmatter 缺 name，已用正文一级标题代替")
    if not name:
        raise SkillParseError("frontmatter 缺 name 字段，且正文没有一级标题可代替")

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", name):
        raise SkillParseError(
            f"技能名 `{name}` 不合法 —— 只能用字母、数字、点、下划线、连字符，且以字母或数字开头"
        )

    desc = str(fm.get("description") or "").strip()
    if not desc:
        warnings.append("frontmatter 缺 description，Agent 将看不到这个技能的用途摘要")

    return ParsedSkill(
        frontmatter=fm,
        body=body,
        name=name,
        version=str(fm.get("version") or "0.0.0").strip(),
        display_name=str(fm.get("display_name") or name).strip(),
        description=desc,
        content_hash=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        warnings=warnings,
    )
