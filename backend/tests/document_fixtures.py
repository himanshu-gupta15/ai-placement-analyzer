"""Access to the committed document fixtures (see tests/fixtures/documents/generate.py)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "documents"

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def job_text() -> str:
    return (FIXTURES / "job_backend.txt").read_text(encoding="utf-8")


_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Override PartName="/word/document.xml" ContentType="{ct}"/></Types>'
)
DOCX_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
DOCM_MAIN = "application/vnd.ms-word.document.macroEnabled.main+xml"


def handmade_docx(
    document_xml: bytes = b"<w:document/>",
    *,
    content_type: str = DOCX_MAIN,
    extra: dict[str, bytes] | None = None,
) -> bytes:
    """A minimal zip shaped like a DOCX (for malformed / malicious variants)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES.format(ct=content_type))
        archive.writestr("word/document.xml", document_xml)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()
