"""技能服务：装库、绑定、装配、按需读取。

一个刻意的约束：**读文件一律经 `_safe_path()`**。
技能包可能来自用户上传的 zip，里面完全可能有 `../../etc/passwd` 这类路径。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import utcnow
from app.domain.models.project import Project
from app.domain.models.skill import ProjectSkill, Skill
from app.errors import NotFound, ValidationError
from app.logging import get_logger
from app.skills.disclosure import SkillBundle, build_outline, extract_section
from app.skills.installer import install_tree

log = get_logger(__name__)

# 单次读文件上限：再大就不该一次性喂给模型
MAX_READ_CHARS = 20000
SEARCH_HITS = 12


async def upsert_skill(
    session: AsyncSession,
    manifest: dict[str, Any],
    *,
    installed_by: str | None,
) -> tuple[Skill, bool]:
    """按 name 幂等写入。返回 (技能, 是否新建)。"""
    name = manifest["name"]
    skill = await session.scalar(select(Skill).where(Skill.name == name))
    created = skill is None
    if skill is None:
        skill = Skill(name=name)
        session.add(skill)

    skill.version = str(manifest.get("version") or "0.0.0")[:32]
    skill.display_name = str(manifest.get("display_name") or name)[:128]
    skill.description = str(manifest.get("description") or "")
    skill.source = str(manifest.get("source") or "local_dir")[:16]
    skill.source_ref = str(manifest.get("source_ref") or "")[:2000]
    skill.root_rel = f"skills/{name}"
    skill.manifest_json = manifest
    stats = manifest.get("stats") or {}
    skill.size_bytes = int(stats.get("bytes") or 0)
    skill.file_count = int(stats.get("files") or 0)
    skill.content_hash = str(manifest.get("content_hash") or "")
    skill.enabled = True
    if installed_by:
        skill.installed_by = installed_by

    await session.commit()
    await session.refresh(skill)
    return skill, created


async def install_local(
    session: AsyncSession, path: Path, *, installed_by: str | None
) -> tuple[Skill, bool]:
    from app.skills import install_from_local_dir

    manifest = install_from_local_dir(path, allowed_roots=settings.skill_import_root_list)
    return await upsert_skill(session, manifest, installed_by=installed_by)


async def install_zip(
    session: AsyncSession, data: bytes, *, filename: str, installed_by: str | None
) -> tuple[Skill, bool]:
    from app.skills import install_from_zip_bytes

    manifest = install_from_zip_bytes(data, filename=filename)
    return await upsert_skill(session, manifest, installed_by=installed_by)


async def install_url(
    session: AsyncSession, url: str, *, installed_by: str | None
) -> tuple[Skill, bool]:
    from app.skills import install_from_url

    manifest = await install_from_url(url)
    return await upsert_skill(session, manifest, installed_by=installed_by)


async def list_skills(session: AsyncSession, *, enabled_only: bool = False) -> list[Skill]:
    stmt = select(Skill).order_by(Skill.enabled.desc(), Skill.name)
    if enabled_only:
        stmt = stmt.where(Skill.enabled.is_(True))
    return list(await session.scalars(stmt))


def list_importable(roots: list[Path]) -> list[dict[str, Any]]:
    """白名单目录里可一键导入的技能。转发到 installer，保持 API 层只依赖 service。"""
    from app.skills.installer import list_importable as _impl

    return _impl(roots)


async def get_skill_by_name(session: AsyncSession, name: str) -> Skill:
    skill = await session.scalar(select(Skill).where(Skill.name == name))
    if skill is None:
        raise NotFound(
            f"技能不存在：{name}",
            detail={"name": name},
            hint="先到「管理后台 → 技能」安装",
        )
    return skill


async def set_enabled(session: AsyncSession, skill_id: str, enabled: bool) -> Skill:
    skill = await session.get(Skill, skill_id)
    if skill is None:
        raise NotFound("技能不存在", detail={"skill_id": skill_id})
    skill.enabled = enabled
    await session.commit()
    await session.refresh(skill)
    return skill


async def delete_skill(session: AsyncSession, skill_id: str) -> None:
    skill = await session.get(Skill, skill_id)
    if skill is None:
        raise NotFound("技能不存在", detail={"skill_id": skill_id})
    root = settings.storage_root / skill.root_rel
    await session.delete(skill)
    await session.commit()
    # 磁盘文件尽力清；沙箱拦了就留着，不影响功能
    import shutil

    try:
        shutil.rmtree(root)
    except OSError as exc:  # pragma: no cover
        log.warning("删除技能目录失败 %s: %s", root, exc)


# ---------------- 项目绑定 ----------------


async def bind(
    session: AsyncSession,
    project_id: str,
    skill_id: str,
    *,
    bound_by: str | None,
    priority: int = 100,
) -> ProjectSkill:
    exists = await session.scalar(
        select(ProjectSkill).where(
            ProjectSkill.project_id == project_id, ProjectSkill.skill_id == skill_id
        )
    )
    if exists is not None:
        exists.enabled = True
        exists.priority = priority
        await session.commit()
        await session.refresh(exists)
        return exists

    skill = await session.get(Skill, skill_id)
    if skill is None:
        raise NotFound("技能不存在", detail={"skill_id": skill_id})

    link = ProjectSkill(
        project_id=project_id, skill_id=skill_id, priority=priority, bound_by=bound_by
    )
    session.add(link)
    await session.commit()
    await session.refresh(link)
    return link


async def unbind(session: AsyncSession, project_id: str, skill_id: str) -> None:
    link = await session.scalar(
        select(ProjectSkill).where(
            ProjectSkill.project_id == project_id, ProjectSkill.skill_id == skill_id
        )
    )
    if link is None:
        raise NotFound("该技能未绑定到此项目", detail={"skill_id": skill_id})
    await session.delete(link)
    await session.commit()


async def list_bindings(session: AsyncSession, project_id: str) -> list[dict[str, Any]]:
    rows = list(
        await session.execute(
            select(ProjectSkill, Skill)
            .join(Skill, Skill.id == ProjectSkill.skill_id)
            .where(ProjectSkill.project_id == project_id)
            .order_by(ProjectSkill.priority, Skill.name)
        )
    )
    out = []
    for link, skill in rows:
        stats = (skill.manifest_json or {}).get("stats") or {}
        out.append(
            {
                "skill_id": skill.id,
                "name": skill.name,
                "version": skill.version,
                "display_name": skill.display_name,
                "description": skill.description,
                "enabled": link.enabled and skill.enabled,
                "priority": link.priority,
                "stats": stats,
                "bound_at": link.created_at.isoformat() if link.created_at else None,
            }
        )
    return out


async def bundles_for_project(session: AsyncSession, project_id: str) -> list[SkillBundle]:
    """取出该项目要用的技能，读正文并算好大纲。"""
    rows = list(
        await session.execute(
            select(ProjectSkill, Skill)
            .join(Skill, Skill.id == ProjectSkill.skill_id)
            .where(
                ProjectSkill.project_id == project_id,
                ProjectSkill.enabled.is_(True),
                Skill.enabled.is_(True),
            )
            .order_by(ProjectSkill.priority, Skill.name)
        )
    )
    bundles: list[SkillBundle] = []
    for link, skill in rows:
        root = settings.storage_root / skill.root_rel
        md = root / "SKILL.md"
        body = ""
        if md.is_file():
            try:
                body = md.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:  # pragma: no cover
                log.warning("读技能正文失败 %s: %s", md, exc)
        # frontmatter 已在装库时剥掉，这里再剥一次以防老包是原样拷的
        if body.startswith("---"):
            idx = body.find("\n---", 3)
            if idx > 0:
                body = body[idx + 4 :]
        manifest = skill.manifest_json or {}
        bundles.append(
            SkillBundle(
                name=skill.name,
                version=skill.version,
                display_name=skill.display_name or skill.name,
                description=skill.description,
                root=str(root),
                body=body,
                outline=build_outline(body),
                references=list(manifest.get("references") or []),
                scripts=list(manifest.get("scripts") or []),
                priority=link.priority,
            )
        )
    return bundles


# ---------------- 按需读取（L3） ----------------


def _safe_path(bundle: SkillBundle, rel: str) -> Path:
    root = Path(bundle.root).resolve()
    if not rel or rel.strip() in (".", "./"):
        rel = "SKILL.md"
    rel = rel.strip().lstrip("/")
    target = (root / rel).resolve()
    if not (target == root or root in target.parents):
        raise ValidationError(
            f"路径 `{rel}` 越出技能目录，已拒绝",
            hint="只能读该技能包内的文件；路径不能包含 ../",
        )
    if not target.is_file():
        raise NotFound(
            f"技能内没有这个文件：{rel}",
            detail={"skill": bundle.name, "path": rel},
            hint=f"可用文件见 manifest；参考文件在 references/ 下，脚本在 scripts/ 下",
        )
    return target


def read_skill_file(
    bundle: SkillBundle,
    *,
    path: str | None = None,
    section: str | None = None,
    max_chars: int = MAX_READ_CHARS,
) -> dict[str, Any]:
    """读技能内文件，或读 SKILL.md 的某一章。

    `section` 优先：它解决的问题是"169KB 技能只想看第 5 章"。
    """
    max_chars = max(1000, min(int(max_chars or MAX_READ_CHARS), MAX_READ_CHARS))

    if section:
        hit = extract_section(bundle.body, bundle.outline, section)
        if hit is None:
            # 模型常见的错法：把参考文件名当章节名。直接告诉它该怎么改。
            key = section.strip().lower()
            file_hits = [r for r in bundle.references if key in r.lower()]
            if file_hits:
                raise NotFound(
                    f"「{section}」是参考文件，不是章节",
                    detail={"section": section, "files": file_hits[:5]},
                    hint=f"改用 read_skill_file(skill='{bundle.name}', path='references/{file_hits[0]}')",
                )
            titles = [s.title for s in bundle.outline][:24]
            raise NotFound(
                f"技能 `{bundle.name}` 的章节里没有「{section}」",
                detail={"section": section, "available_sections": titles},
                hint=(
                    "章节标题可只写一部分（如 '机位' 匹配含该词的第一章）；"
                    "若这条规则在参考文件里，用 search_skill 搜关键词定位"
                ),
            )
        title, text = hit
        truncated = len(text) > max_chars
        return {
            "skill": bundle.name,
            "kind": "section",
            "title": title,
            "chars": len(text),
            "truncated": truncated,
            "content": text[:max_chars] + ("\n…（已截断）" if truncated else ""),
        }

    rel = path or "SKILL.md"
    target = _safe_path(bundle, rel)
    raw = target.read_text(encoding="utf-8", errors="replace")
    if rel == "SKILL.md":
        # 整份正文再剥一次 frontmatter
        if raw.startswith("---"):
            idx = raw.find("\n---", 3)
            if idx > 0:
                raw = raw[idx + 4 :]
    truncated = len(raw) > max_chars
    return {
        "skill": bundle.name,
        "kind": "file",
        "path": rel,
        "chars": len(raw),
        "truncated": truncated,
        "content": raw[:max_chars] + ("\n…（已截断，可用 section 精确读某一章）" if truncated else ""),
    }


def search_skill(bundle: SkillBundle, keyword: str, *, limit: int = SEARCH_HITS) -> dict[str, Any]:
    """在正文与 references 里搜关键词，返回命中行及所属章节。

    这是"我知道有这个规则但不知道在哪"的解法：比 read_skill_file 更省上下文。
    """
    kw = keyword.strip()
    if not kw:
        raise ValidationError("搜索关键词不能为空")
    low = kw.lower()
    root = Path(bundle.root)

    hits: list[dict[str, Any]] = []

    def _scan(text: str, where: str, *, section_of: list[Any] | None = None) -> None:
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if low not in line.lower():
                continue
            if not line.strip():
                continue
            pos = sum(len(x) + 1 for x in lines[:i])
            sec = ""
            if section_of:
                for s in section_of:
                    if s.start <= pos < s.end:
                        sec = s.title
                        break
            hits.append(
                {
                    "where": where,
                    "section": sec,
                    "line": i + 1,
                    "text": line.strip()[:240],
                }
            )
            if len(hits) >= limit * 3:
                return

    _scan(bundle.body, "SKILL.md", section_of=bundle.outline)
    for ref in bundle.references:
        if len(hits) >= limit * 3:
            break
        p = root / "references" / ref
        if not p.is_file():
            continue
        try:
            _scan(p.read_text(encoding="utf-8", errors="replace"), f"references/{ref}")
        except OSError:
            continue

    # 同一章节只留第一条，避免刷屏
    seen: set[tuple[str, str]] = set()
    dedup: list[dict[str, Any]] = []
    for h in hits:
        key = (h["where"], h["section"] or h["text"][:40])
        if key in seen:
            continue
        seen.add(key)
        dedup.append(h)
        if len(dedup) >= limit:
            break

    return {
        "skill": bundle.name,
        "keyword": kw,
        "hits": len(dedup),
        "items": dedup,
        "next_step": "用 read_skill_file(section=...) 读命中章节，或用 path=... 读参考文件",
    }
