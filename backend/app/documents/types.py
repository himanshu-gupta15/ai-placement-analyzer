from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class PageText:
    """Text of one page (PDF) or of the whole document (DOCX has no pages)."""

    number: int | None
    text: str
    has_images: bool = False
    likely_scanned: bool = False
    ocr_applied: bool = False

    @property
    def is_empty(self) -> bool:
        return not self.text.strip() and not self.has_images


@dataclass(slots=True)
class ExtractedDocument:
    file_type: str
    extractor: str
    pages: list[PageText]
    page_count: int | None
    # Lines the source marked as headings (DOCX heading styles); sectioning hints.
    heading_hints: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def raw_text(self) -> str:
        # Form feed between pages, as in classic text extraction.
        return "\f".join(page.text for page in self.pages)


@dataclass(frozen=True, slots=True)
class PageSpan:
    number: int | None
    char_start: int
    char_end: int


@dataclass(slots=True)
class NormalizedDocument:
    text: str
    page_spans: list[PageSpan]

    def page_at(self, offset: int) -> int | None:
        for span in self.page_spans:
            if span.char_start <= offset < span.char_end:
                return span.number
        return self.page_spans[-1].number if self.page_spans else None
