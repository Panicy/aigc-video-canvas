"""技能安装：把一份技能包落到 data/skills/<name>/ 并建成索引。

三种来源（本地目录 / zip 上传 / 远端 URL）最终都收敛到 `install_tree()`，
保证"装进来的东西"只有一种形态，后面装配上下文时不必区分来源。
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.errors import ValidationError
from app.logging import get_logger
from app.skills.frontmatter import SkillParseError, parse_skill_md

log = get_logger(__name__)

SKIP_DIRS = {"__pycache__", ".git", ".gitignore", "node_modules", "__MACOSX", ".idea", ".vscode"}
SKIP_FILES = {".DS_Store", "Thumbs.db", ".gitignore"}
TEXT_SUFFIXES = {".md", ".txt", ".py", ".mjs", ".js", ".json", ".yaml", ".yml", ".csv", ".ts", ".tsx"}
MAX_SKILL_BYTES = 100 * 1024**3 // 1024  # 100 MiB，够任何技能包
MAX_URL_BYTES = 100 * 1024 * 1024


@dataclass(slots=True)
class SkillTree:
    """扫描结果：装了什么、占多大、哪些是文本。"""

    files: list[dict[str, Any]] = field(default_factory=list)
    total_bytes: int = 0
    ref_list: list[str] = field(default_factory=list)
    script_list: list[str] = field(default_factory=list)

    @property
    def has_references(self) -> bool:
        return bool(self.ref_list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "files": self.files,
            "total_bytes": self.total_bytes,
            "references": self.ref_list,
            "scripts": self.script_list,
        }


def _is_text(path: Path) -> bool:
    return path.suffix.lower() in TEXT_SUFFIXES


def scan_tree(root: Path) -> SkillTree:
    """遍历技能目录。参考文件清单要按目录归类，供 L1 索引显示。"""
    tree = SkillTree()
    for p in sorted(root.rglob("*")):
        if p.is_dir():
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if p.name in SKIP_FILES:
            continue
        rel = p.as_posix()
        try:
            size = p.stat().st_size
        except OSError:
            continue
        rel_path = p.relative_to(root).as_posix()
        tree.files.append(
            {
                "path": rel_path,
                "size": size,
                "text": _is_text(p),
            }
        )
        tree.total_bytes += size
        if rel_path.startswith("references/"):
            tree.ref_list.append(rel_path[len("references/") :])
        elif rel_path.startswith("scripts/"):
            tree.script_list.append(rel_path[len("scripts/") :])
    if tree.total_bytes > MAX_SKILL_BYTES:
        raise ValidationError(
            f"技能包 {tree.total_bytes // 1024 // 1024} MiB，超过 100 MiB 上限",
            detail={"total_bytes": tree.total_bytes},
        )
    return tree


def find_skill_md(root: Path) -> Path:
    """SKILL.md 允许在根层，也允许在唯一的一层子目录里（zip 常带这层壳）。"""
    direct = root / "SKILL.md"
    if direct.is_file():
        return direct
    candidates = [p for p in root.glob("*/SKILL.md") if p.is_file()]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise ValidationError(
            "没找到 SKILL.md —— 技能包根目录下必须有 SKILL.md 文件",
            hint="WorkBuddy 技能格式：SKILL.md（YAML frontmatter + Markdown 正文）",
        )
    names = [c.parent.name for c in candidates[:6]]
    raise ValidationError(
        f"发现 {len(candidates)} 个 SKILL.md，无法判断用哪个",
        detail={"candidates": names},
        hint="技能包只能包含一个技能；多个技能请分别打包",
    )


def _safe_extract(zip_path: Path, dest: Path) -> None:
    """解压 zip —— 严格拦 `../` 越界与绝对路径，防 zip slip。"""
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            # 归一化后必须仍在 dest 内
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest.resolve()) + "/"):
                raise ValidationError(
                    f"zip 内含非法路径 `{name}`，已拒绝安装",
                    hint="这是 zip slip 防护：包内文件不能写到解压目录之外",
                )
            total += info.file_size
            if total > MAX_URL_BYTES:
                raise ValidationError("zip 解压后超过 100 MiB，已拒绝")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def _rm_tree(path: Path) -> None:
    """尽力删除。沙箱可能拦 EPERM，删不掉不算致命。"""
    try:
        shutil.rmtree(path)
    except OSError as exc:  # pragma: no cover
        log.warning("清理目录失败 %s: %s", path, exc)


def install_tree(src_root: Path, *, source: str, source_ref: str) -> dict[str, Any]:
    """把 `src_root` 里的技能落到 data/skills/<name>/ 并返回 manifest。

    src_root 可以是临时解压目录，也可以是白名单里的本地目录。
    """
    skill_md = find_skill_md(src_root)
    # zip 带了一层壳时，真正的技能根是 SKILL.md 的父目录
    real_root = skill_md.parent

    try:
        parsed = parse_skill_md(skill_md.read_text(encoding="utf-8", errors="replace"))
    except SkillParseError as exc:
        raise ValidationError(str(exc), hint="检查 SKILL.md 的 frontmatter 是否完整") from exc

    tree = scan_tree(real_root)
    skills_root = settings.skills_root
    skills_root.mkdir(parents=True, exist_ok=True)

    final = skills_root / parsed.name
    staging = Path(tempfile.mkdtemp(prefix=f".staging-{parsed.name}-", dir=skills_root))
    try:
        # 先拷到 staging，解析成功后再原子替换 —— 失败不会破坏已装的旧版本
        for item in real_root.iterdir():
            if item.name in SKIP_DIRS or item.name in SKIP_FILES:
                continue
            dest = staging / item.name
            if item.is_dir():
                shutil.copytree(item, dest, ignore=shutil.ignore_patterns(*SKIP_DIRS))
            else:
                shutil.copy2(item, dest)

        backup: Path | None = None
        if final.exists():
            backup = skills_root / f".trash-{parsed.name}-{hashlib.sha256(str(final).encode()).hexdigest()[:8]}"
            try:
                final.rename(backup)
            except OSError:
                backup = None
        staging.rename(final)
        if backup is not None:
            _rm_tree(backup)
    except Exception:
        _rm_tree(staging)
        raise

    manifest = {
        "frontmatter": parsed.frontmatter,
        "name": parsed.name,
        "version": parsed.version,
        "display_name": parsed.display_name,
        "description": parsed.description,
        "content_hash": parsed.content_hash,
        "stats": {
            "files": len(tree.files),
            "bytes": tree.total_bytes,
            "references": len(tree.ref_list),
            "scripts": len(tree.script_list),
        },
        "references": tree.ref_list,
        "scripts": tree.script_list,
        "files": tree.files,
        "warnings": parsed.warnings,
        "source": source,
        "source_ref": source_ref,
    }
    log.info(
        "技能已安装 %s v%s（%s 文件 / %s KB / %s 份参考）",
        parsed.name,
        parsed.version,
        len(tree.files),
        tree.total_bytes // 1024,
        len(tree.ref_list),
    )
    return manifest


def install_from_local_dir(path: Path, *, allowed_roots: Iterable[Path]) -> dict[str, Any]:
    """从本机目录安装。只允许白名单根目录，防止被当成任意文件读取的口子。"""
    src = path.expanduser().resolve()
    if not src.is_dir():
        raise ValidationError(f"目录不存在：{path}")

    roots = [r.resolve() for r in allowed_roots]
    if not roots:
        raise ValidationError(
            "未配置技能导入白名单",
            hint="在 backend/.env 设置 SKILL_IMPORT_ROOTS，例如 /Users/you/.workbuddy/skills",
        )
    if not any(src == r or r in src.parents for r in roots):
        raise ValidationError(
            "该目录不在技能导入白名单内，已拒绝",
            detail={"path": str(src), "allowed_roots": [str(r) for r in roots]},
            hint="把目录加到 SKILL_IMPORT_ROOTS，或改用 zip 上传",
        )
    return install_tree(src, source="local_dir", source_ref=str(src))


def install_from_zip_bytes(data: bytes, *, filename: str = "upload.zip") -> dict[str, Any]:
    if not data:
        raise ValidationError("上传内容为空")
    if len(data) > MAX_URL_BYTES:
        raise ValidationError(f"zip 有 {len(data) // 1024 // 1024} MiB，超过 100 MiB 上限")

    tmp = Path(tempfile.mkdtemp(prefix="skill-zip-"))
    try:
        zip_path = tmp / "upload.zip"
        zip_path.write_bytes(data)
        extracted = tmp / "x"
        extracted.mkdir()
        try:
            _safe_extract(zip_path, extracted)
        except zipfile.BadZipFile as exc:
            raise ValidationError("不是合法的 zip 文件", detail={"filename": filename}) from exc
        return install_tree(extracted, source="zip", source_ref=filename)
    finally:
        _rm_tree(tmp)


async def install_from_url(url: str) -> dict[str, Any]:
    """从远端 URL 拉 zip。只接受 http/https，且有大小上限。"""
    if not url.startswith(("http://", "https://")):
        raise ValidationError("URL 必须以 http:// 或 https:// 开头")

    tmp = Path(tempfile.mkdtemp(prefix="skill-url-"))
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            async with client.stream("GET", url) as resp:
                if resp.status_code != 200:
                    raise ValidationError(
                        f"下载失败，HTTP {resp.status_code}", detail={"url": url}
                    )
                buf = bytearray()
                async for chunk in resp.aiter_bytes(65536):
                    buf.extend(chunk)
                    if len(buf) > MAX_URL_BYTES:
                        raise ValidationError("远端包超过 100 MiB，已中止下载")
        return install_from_zip_bytes(bytes(buf), filename=url.rsplit("/", 1)[-1] or "remote.zip")
    finally:
        _rm_tree(tmp)


def list_importable(allowed_roots: Iterable[Path]) -> list[dict[str, Any]]:
    """列出白名单里可一键导入的技能（含是否已装、版本）。"""
    out: list[dict[str, Any]] = []
    for root in allowed_roots:
        root = root.expanduser()
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            md = child / "SKILL.md"
            if not md.is_file():
                continue
            try:
                parsed = parse_skill_md(md.read_text(encoding="utf-8", errors="replace"))
            except SkillParseError as exc:
                out.append(
                    {
                        "name": child.name,
                        "path": str(child),
                        "ok": False,
                        "error": str(exc),
                    }
                )
                continue
            out.append(
                {
                    "name": parsed.name,
                    "version": parsed.version,
                    "display_name": parsed.display_name,
                    "description": parsed.description[:300],
                    "path": str(child),
                    "ok": True,
                    "bytes": sum(
                        f.stat().st_size for f in child.rglob("*") if f.is_file()
                    ),
                    "references": len(list((child / "references").glob("*")))
                    if (child / "references").is_dir()
                    else 0,
                }
            )
    return out
