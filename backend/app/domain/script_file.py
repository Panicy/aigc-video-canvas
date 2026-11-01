"""Extract plain screenplay text from user-uploaded files without persisting the source file."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from app.errors import ValidationError


SUPPORTED_SCRIPT_EXTENSIONS = {".txt", ".md", ".markdown", ".fountain", ".docx"}
MAX_SCRIPT_FILE_BYTES = 10 * 1024 * 1024
MAX_SCRIPT_TEXT_CHARS = 200_000

_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_WORD_PARAGRAPH = f"{{{_WORD_NS}}}p"
_WORD_TEXT = f"{{{_WORD_NS}}}t"
_WORD_TAB = f"{{{_WORD_NS}}}tab"
_WORD_BREAK = f"{{{_WORD_NS}}}br"


def _decode_plain_text(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValidationError("无法识别文件编码，请转为 UTF-8 后重试")
    if "\x00" in text:
        raise ValidationError("文件不是可读的纯文本")
    return text


def _extract_docx(raw: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            document_xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValidationError("无法读取 DOCX，请确认文件没有损坏") from exc
    try:
        root = ElementTree.fromstring(document_xml)
    except ElementTree.ParseError as exc:
        raise ValidationError("DOCX 正文结构损坏") from exc

    paragraphs: list[str] = []
    for paragraph in root.iter(_WORD_PARAGRAPH):
        parts: list[str] = []
        for node in paragraph.iter():
            if node.tag == _WORD_TEXT and node.text:
                parts.append(node.text)
            elif node.tag == _WORD_TAB:
                parts.append("\t")
            elif node.tag == _WORD_BREAK:
                parts.append("\n")
        paragraphs.append("".join(parts).strip())
    return "\n".join(paragraphs)


def extract_script_text(filename: str, raw: bytes) -> str:
    """Return normalized screenplay text for a supported file."""
    extension = Path(filename or "").suffix.lower()
    if extension not in SUPPORTED_SCRIPT_EXTENSIONS:
        supported = "、".join(sorted(SUPPORTED_SCRIPT_EXTENSIONS))
        raise ValidationError(f"不支持 {extension or '无扩展名'} 文件，请上传 {supported}")
    if not raw:
        raise ValidationError("上传的剧本文件是空的")
    if len(raw) > MAX_SCRIPT_FILE_BYTES:
        raise ValidationError("剧本文件超过 10MB，请精简或分批导入")

    text = _extract_docx(raw) if extension == ".docx" else _decode_plain_text(raw)
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) < 10:
        raise ValidationError("文件正文太短，至少需要 10 个字")
    if len(text) > MAX_SCRIPT_TEXT_CHARS:
        raise ValidationError("剧本正文超过 20 万字，请分批导入")
    return text

