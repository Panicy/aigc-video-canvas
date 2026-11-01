from __future__ import annotations

import io
import zipfile

import pytest

from app.domain.script_file import extract_script_text
from app.errors import ValidationError


def _docx_with_paragraphs(*paragraphs: str) -> bytes:
    body = "".join(
        f'<w:p><w:r><w:t>{paragraph}</w:t></w:r></w:p>' for paragraph in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("word/document.xml", document)
    return output.getvalue()


def test_extract_utf8_and_gb18030_script_text() -> None:
    script = "第一集 旧仓库\n林遥：账本留下。"
    assert extract_script_text("story.txt", script.encode()) == script
    assert extract_script_text("story.fountain", script.encode("gb18030")) == script


def test_extract_docx_preserves_paragraph_boundaries() -> None:
    raw = _docx_with_paragraphs("第一集 旧仓库", "林遥：账本留下。")
    assert extract_script_text("story.docx", raw) == "第一集 旧仓库\n林遥：账本留下。"


def test_reject_unsupported_or_broken_script_file() -> None:
    with pytest.raises(ValidationError):
        extract_script_text("story.pdf", b"a" * 100)
    with pytest.raises(ValidationError):
        extract_script_text("story.docx", b"not-a-docx")
