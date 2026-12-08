"""Text normalization that keeps a page map.

Normalized text is what the sectionizer, the LLM and the evidence checks see;
the raw text is stored unchanged next to it. Normalization is deliberately
conservative: it fixes encoding artefacts (ligatures, odd spaces, bullets,
hyphenation at line ends) but never reorders or drops words.
"""

from __future__ import annotations

import re
import unicodedata

from app.documents.types import NormalizedDocument, PageSpan, PageText

PAGE_SEPARATOR = "\n\n"

_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"), None)
_SPACES = re.compile(r"[ \t  -   　]+")
# Bullet glyphs (incl. Wingdings/Symbol private-use bullets PDFs often emit).
_BULLET = re.compile(r"^[ \t]*[•▪●◦‣∙·■□▫◆◇➢➤►▶✓✔\-–—*](?=\s)[ \t]*", re.M)
_HYPHEN_BREAK = re.compile(r"(?<=[a-z])-\n(?=[a-z])")
_MANY_NEWLINES = re.compile(r"\n{3,}")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)  # also expands ligatures (ﬁ -> fi)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    text = text.translate(_ZERO_WIDTH)
    text = _CONTROL.sub(" ", text)
    text = _BULLET.sub("• ", text)
    text = _HYPHEN_BREAK.sub("", text)
    text = "\n".join(_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    text = _MANY_NEWLINES.sub("\n\n", text)
    return text.strip()


def normalize_pages(pages: list[PageText]) -> NormalizedDocument:
    parts: list[str] = []
    spans: list[PageSpan] = []
    offset = 0
    for page in pages:
        normalized = normalize_text(page.text)
        if not normalized:
            continue
        if parts:
            offset += len(PAGE_SEPARATOR)
        spans.append(PageSpan(page.number, offset, offset + len(normalized)))
        parts.append(normalized)
        offset += len(normalized)
    return NormalizedDocument(text=PAGE_SEPARATOR.join(parts), page_spans=spans)
