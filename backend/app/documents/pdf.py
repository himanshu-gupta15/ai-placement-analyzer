"""PDF text extraction with PyMuPDF.

* Text is read per page from text blocks. Two-column layouts (common in
  resumes) are detected and read column by column instead of line by line
  across both columns.
* Pages with (almost) no text but with images are "likely scanned". They are
  OCRed when an OCR engine is enabled; otherwise the document fails with
  ``OCR_REQUIRED`` if too little text remains.
* Password-protected, damaged and over-long documents fail with specific codes.

Licence note: PyMuPDF is AGPL-3.0 (commercial licences available from Artifex).
"""

from __future__ import annotations

from typing import Any

import pymupdf

from app.core.config import Settings
from app.core.errors import ErrorCode
from app.documents.errors import (
    CORRUPTED_MESSAGE,
    ENCRYPTED_MESSAGE,
    NO_TEXT_MESSAGE,
    SCANNED_MESSAGE,
    DocumentExtractionError,
)
from app.documents.ocr import OcrEngine
from app.documents.types import ExtractedDocument, PageText

EXTRACTOR_NAME = "pymupdf"
# A page with fewer meaningful characters than this has no usable text layer.
MIN_PAGE_CHARS = 20
# A document with less text than this cannot be a resume or job description.
MIN_DOCUMENT_CHARS = 50
_OCR_DPI = 300
_METADATA_FIELDS = ("format", "creator", "producer")

Block = tuple[float, float, float, float, str]


def probe_pdf(data: bytes, settings: Settings) -> int:
    """Cheap upload-time check: returns the page count or raises a clear error."""
    document = _open(data)
    try:
        if document.page_count > settings.document_max_pages:
            raise _too_long(settings)
        return int(document.page_count)
    finally:
        document.close()


# MuPDF prints repair warnings for damaged files to stderr; we report them ourselves.
_library: Any = pymupdf
_library.TOOLS.mupdf_display_errors(False)
_library.TOOLS.mupdf_display_warnings(False)


def _open(data: bytes) -> Any:
    # PyMuPDF ships without complete type hints; treat its objects as Any.
    library: Any = pymupdf
    try:
        document = library.open(stream=data, filetype="pdf")
    except Exception as exc:  # PyMuPDF raises several types for malformed input
        raise DocumentExtractionError(ErrorCode.DOCUMENT_CORRUPTED, CORRUPTED_MESSAGE) from exc
    if document.needs_pass:
        document.close()
        raise DocumentExtractionError(ErrorCode.DOCUMENT_ENCRYPTED, ENCRYPTED_MESSAGE)
    if document.page_count == 0:
        document.close()
        raise DocumentExtractionError(ErrorCode.DOCUMENT_CORRUPTED, CORRUPTED_MESSAGE)
    return document


def _too_long(settings: Settings) -> DocumentExtractionError:
    return DocumentExtractionError(
        ErrorCode.DOCUMENT_TOO_LONG,
        f"This document is too long. The limit is {settings.document_max_pages} pages.",
    )


def _meaningful_chars(text: str) -> int:
    return sum(1 for ch in text if ch.isalnum())


def _looks_garbled(text: str) -> bool:
    """Broken font encodings yield replacement characters or private-use glyphs."""
    if not text:
        return False
    bad = sum(1 for ch in text if ch == "�" or "" <= ch <= "")
    return bad / len(text) > 0.3


def order_blocks(blocks: list[Block], page_width: float) -> list[Block]:
    """Reading order for a page.

    Single-column pages are read top to bottom. For two-column layouts, the
    header band (everything above where both columns start, e.g. name and
    contact line) comes first, then the left column, then the right column,
    then any full-width blocks below.
    """
    by_y = lambda b: (round(b[1], 1), b[0])  # noqa: E731
    if len(blocks) < 4:
        return sorted(blocks, key=by_y)
    mid = page_width / 2
    tolerance = page_width * 0.05

    def is_left(b: Block) -> bool:
        return b[2] <= mid + tolerance

    def is_right(b: Block) -> bool:
        return b[0] >= mid - tolerance and not is_left(b)

    left = [b for b in blocks if is_left(b)]
    right = [b for b in blocks if is_right(b)]
    if len(left) < 2 or len(right) < 2:
        return sorted(blocks, key=by_y)
    columns_top = max(min(b[1] for b in left), min(b[1] for b in right))
    header = [b for b in blocks if b[3] <= columns_top + 1]
    body = [b for b in blocks if b not in header]
    left = [b for b in body if is_left(b)]
    right = [b for b in body if is_right(b)]
    full = [b for b in body if b not in left and b not in right]
    if not left or not right:
        return sorted(blocks, key=by_y)
    left_span = (min(b[1] for b in left), max(b[3] for b in left))
    right_span = (min(b[1] for b in right), max(b[3] for b in right))
    if min(left_span[1], right_span[1]) - max(left_span[0], right_span[0]) <= 0:
        return sorted(blocks, key=by_y)  # side by side blocks that never overlap: not columns
    return [
        *sorted(header, key=by_y),
        *sorted(left, key=by_y),
        *sorted(right, key=by_y),
        *sorted(full, key=by_y),
    ]


def _page_text(page: Any) -> str:
    raw_blocks = page.get_text("blocks")
    blocks: list[Block] = [
        (b[0], b[1], b[2], b[3], b[4]) for b in raw_blocks if b[6] == 0 and b[4].strip()
    ]
    ordered = order_blocks(blocks, float(page.rect.width))
    return "\n".join(block[4].rstrip("\n") for block in ordered)


def extract_pdf(data: bytes, settings: Settings, ocr: OcrEngine) -> ExtractedDocument:
    document = _open(data)
    try:
        if document.page_count > settings.document_max_pages:
            raise _too_long(settings)
        pages: list[PageText] = []
        warnings: list[str] = []
        for index, page in enumerate(document):
            text = _page_text(page)
            has_images = bool(page.get_images(full=False))
            usable = _meaningful_chars(text) >= MIN_PAGE_CHARS and not _looks_garbled(text)
            entry = PageText(number=index + 1, text=text if usable else "", has_images=has_images)
            if not usable and (has_images or _looks_garbled(text)):
                entry.likely_scanned = True
                if ocr.enabled:
                    png = page.get_pixmap(dpi=_OCR_DPI).tobytes("png")
                    entry.text = ocr.recognize(png, page_number=index + 1)
                    entry.ocr_applied = True
            elif not usable and text.strip():
                entry.text = text  # short but real text, e.g. a page with one line
            pages.append(entry)
        repaired = bool(getattr(document, "is_repaired", False))
        metadata: dict[str, Any] = {
            key: str(value)[:200]
            for key, value in (document.metadata or {}).items()
            if key in _METADATA_FIELDS and value
        }
    finally:
        document.close()

    total_chars = sum(_meaningful_chars(p.text) for p in pages)
    scanned = [p.number for p in pages if p.likely_scanned and not p.ocr_applied]
    if total_chars < MIN_DOCUMENT_CHARS:
        if repaired:  # MuPDF had to rebuild a broken file and found nothing usable
            raise DocumentExtractionError(ErrorCode.DOCUMENT_CORRUPTED, CORRUPTED_MESSAGE)
        if scanned:
            raise DocumentExtractionError(ErrorCode.OCR_REQUIRED, SCANNED_MESSAGE)
        raise DocumentExtractionError(ErrorCode.NO_TEXT_FOUND, NO_TEXT_MESSAGE)
    if sum(len(p.text) for p in pages) > settings.document_max_text_chars:
        raise DocumentExtractionError(
            ErrorCode.DOCUMENT_TOO_LONG, "This document contains too much text to analyze."
        )
    if scanned:
        warnings.append("pages_without_text_layer")
    if repaired:
        warnings.append("file_was_repaired")
    empty = [p.number for p in pages if p.is_empty]
    if empty:
        warnings.append("empty_pages")
    metadata.update(
        {
            "scanned_pages": scanned,
            "empty_pages": empty,
            "ocr_pages": [p.number for p in pages if p.ocr_applied],
        }
    )
    return ExtractedDocument(
        file_type="pdf",
        extractor=f"{EXTRACTOR_NAME}-{pymupdf.VersionBind}",
        pages=pages,
        page_count=len(pages),
        metadata=metadata,
        warnings=warnings,
    )
