"""技能子系统：解析、安装、装配、按需读取。"""

from app.skills.disclosure import SkillBundle, assemble, build_outline, extract_section
from app.skills.frontmatter import ParsedSkill, SkillParseError, parse_skill_md
from app.skills.installer import (
    install_from_local_dir,
    install_from_url,
    install_from_zip_bytes,
    list_importable,
    scan_tree,
)

__all__ = [
    "SkillBundle",
    "assemble",
    "build_outline",
    "extract_section",
    "ParsedSkill",
    "SkillParseError",
    "parse_skill_md",
    "install_from_local_dir",
    "install_from_url",
    "install_from_zip_bytes",
    "list_importable",
    "scan_tree",
]
