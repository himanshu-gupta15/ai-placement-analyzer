"""Dispatch to the right extractor (synchronous; callers run it in a thread)."""

from __future__ import annotations

from app.core.config import Settings
from app.documents.docx import extract_docx, probe_docx
from app.documents.ocr import OcrEngine
from app.documents.pdf import extract_pdf, probe_pdf
from app.documents.types import ExtractedDocument
from app.documents.validation import FileType


def extract_document(
    data: bytes, file_type: FileType, settings: Settings, ocr: OcrEngine
) -> ExtractedDocument:
    if file_type is FileType.PDF:
        return extract_pdf(data, settings, ocr)
    return extract_docx(data, settings)


def probe_document(data: bytes, file_type: FileType, settings: Settings) -> int | None:
    """Fast upload-time check (opens the file, no full extraction); returns page count."""
    if file_type is FileType.PDF:
        return probe_pdf(data, settings)
    probe_docx(data)
    return None
