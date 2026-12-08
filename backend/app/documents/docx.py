"""DOCX text extraction with python-docx.

Reads the body in document order, including what simple extractors miss:
tables (merged cells de-duplicated, nested tables), content controls
(``w:sdt``, common in resume templates), text boxes (``w:txbxContent``,
without the duplicate VML fallback copy) and page headers (where many
resumes put contact details). Paragraphs styled as headings are reported as
sectioning hints. The XML parser used by python-docx does not resolve
external entities; the archive itself was size-checked at upload.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from typing import Any

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree

from app.core.config import Settings
from app.core.errors import ErrorCode
from app.documents.errors import CORRUPTED_MESSAGE, NO_TEXT_MESSAGE, DocumentExtractionError
from app.documents.pdf import MIN_DOCUMENT_CHARS
from app.documents.types import ExtractedDocument, PageText

EXTRACTOR_NAME = "python-docx"

_P, _TBL, _SDT = qn("w:p"), qn("w:tbl"), qn("w:sdt")
_SDT_CONTENT, _TXBX = qn("w:sdtContent"), qn("w:txbxContent")
_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_NUM_PR = qn("w:numPr")


def _open(data: bytes) -> Any:
    try:
        return Document(io.BytesIO(data))
    except (
        PackageNotFoundError,
        zipfile.BadZipFile,
        KeyError,
        ValueError,
        etree.XMLSyntaxError,
        AttributeError,
    ) as exc:
        raise DocumentExtractionError(ErrorCode.DOCUMENT_CORRUPTED, CORRUPTED_MESSAGE) from exc


def probe_docx(data: bytes) -> None:
    _open(data)


def _is_heading(paragraph: Paragraph) -> bool:
    try:
        name = (paragraph.style.name or "") if paragraph.style is not None else ""
    except (KeyError, ValueError):
        return False
    # "Title" is usually the person's name, not a section heading.
    return name.lower().startswith("heading")


def _is_list_item(paragraph: Paragraph) -> bool:
    ppr = paragraph._p.pPr
    if ppr is not None and ppr.find(_NUM_PR) is not None:
        return True
    try:  # numbering inherited from a list style ("List Bullet", "List Number")
        name = (paragraph.style.name or "") if paragraph.style is not None else ""
    except (KeyError, ValueError):
        return False
    return name.lower().startswith("list")


def _textbox_paragraphs(element: Any, parent: Any) -> Iterator[Paragraph]:
    for box in element.iter(_TXBX):
        # Word stores text boxes twice (DrawingML + VML fallback); read one copy.
        if any(ancestor.tag == _MC_FALLBACK for ancestor in box.iterancestors()):
            continue
        for p in box.iter(_P):
            yield Paragraph(p, parent)


class _Collector:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.headings: list[str] = []

    def paragraph(self, paragraph: Paragraph) -> None:
        text = paragraph.text.strip()
        if text:
            if _is_heading(paragraph):
                self.headings.append(text)
            self.lines.append(f"• {text}" if _is_list_item(paragraph) else text)
        for inner in _textbox_paragraphs(paragraph._p, paragraph._parent):
            self.paragraph(inner)

    def table(self, table: Table) -> None:
        for row in table.rows:
            seen: set[int] = set()
            cells: list[str] = []
            for cell in row.cells:
                if id(cell._tc) in seen:  # merged cells repeat the same element
                    continue
                seen.add(id(cell._tc))
                inner = _Collector()
                inner.block_items(cell._tc, cell)
                self.headings.extend(inner.headings)
                text = " ".join(line for line in inner.lines if line)
                if text:
                    cells.append(text)
            if cells:
                self.lines.append(" | ".join(cells))

    def block_items(self, container: Any, parent: Any) -> None:
        for child in container.iterchildren():
            if child.tag == _P:
                self.paragraph(Paragraph(child, parent))
            elif child.tag == _TBL:
                self.table(Table(child, parent))
            elif child.tag == _SDT:
                content = child.find(_SDT_CONTENT)
                if content is not None:
                    self.block_items(content, parent)


def extract_docx(data: bytes, settings: Settings) -> ExtractedDocument:
    document = _open(data)
    warnings: list[str] = []
    header = _Collector()
    seen_headers: set[str] = set()
    try:
        for section in document.sections:
            for part in (section.first_page_header, section.header):
                if part is None or part.is_linked_to_previous:
                    continue
                collector = _Collector()
                collector.block_items(part._element, part)
                text = "\n".join(collector.lines)
                if text and text not in seen_headers:
                    seen_headers.add(text)
                    header.lines.extend(collector.lines)
    except (KeyError, ValueError, AttributeError):
        warnings.append("headers_unreadable")

    body = _Collector()
    try:
        body.block_items(document.element.body, document._body)
    except (KeyError, ValueError, AttributeError) as exc:
        raise DocumentExtractionError(ErrorCode.DOCUMENT_CORRUPTED, CORRUPTED_MESSAGE) from exc

    lines = header.lines + body.lines
    text = "\n".join(lines)
    if sum(1 for ch in text if ch.isalnum()) < MIN_DOCUMENT_CHARS:
        raise DocumentExtractionError(ErrorCode.NO_TEXT_FOUND, NO_TEXT_MESSAGE)
    if len(text) > settings.document_max_text_chars:
        raise DocumentExtractionError(
            ErrorCode.DOCUMENT_TOO_LONG, "This document contains too much text to analyze."
        )
    core = document.core_properties
    metadata = {"title": (core.title or "")[:200]} if core.title else {}
    if header.lines:
        metadata["header_lines"] = len(header.lines)
    return ExtractedDocument(
        file_type="docx",
        extractor=EXTRACTOR_NAME,
        pages=[PageText(number=None, text=text)],
        page_count=None,
        heading_hints=body.headings,
        metadata=metadata,
        warnings=warnings,
    )
