"""Locate evidence quotes in the normalized document text.

The LLM must quote the document for every extracted item. A quote counts as
evidence only if it is found in the text: exactly, or ignoring case,
whitespace, punctuation spacing and bullet glyphs. Quotes elided with "..."
match if the first and last fragments occur in order nearby. Located quotes
get character offsets and a page number; unlocated ones mean the model may
have invented the item, and callers drop it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.documents.types import NormalizedDocument

MIN_QUOTE_CHARS = 2
_ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…)\s*")
_MAX_ELLIPSIS_SPAN = 600


@dataclass(frozen=True, slots=True)
class Located:
    char_start: int
    char_end: int
    page: int | None

    def as_dict(self, quote: str) -> dict[str, object]:
        return {
            "quote": quote,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "page": self.page,
        }


def _fold_char(ch: str) -> str:
    if ch.isspace() or ch in "•":
        return " "
    return unicodedata.normalize("NFKC", ch).casefold()


class EvidenceIndex:
    def __init__(self, document: NormalizedDocument) -> None:
        self._document = document
        self._text = document.text
        folded: list[str] = []
        index_map: list[int] = []
        previous_space = True
        for position, ch in enumerate(self._text):
            folded_ch = _fold_char(ch)
            if folded_ch == " ":
                if previous_space:
                    continue
                previous_space = True
            else:
                previous_space = False
            for part in folded_ch:
                folded.append(part)
                index_map.append(position)
        self._folded = "".join(folded)
        self._map = index_map

    @staticmethod
    def _fold(quote: str) -> str:
        folded = "".join(_fold_char(ch) for ch in quote)
        return re.sub(r"\s+", " ", folded).strip()

    def _find_folded(self, needle: str, start: int = 0) -> tuple[int, int] | None:
        if len(needle) < MIN_QUOTE_CHARS:
            return None
        position = self._folded.find(needle, start)
        if position < 0:
            return None
        end = position + len(needle) - 1
        return self._map[position], self._map[end] + 1

    def locate(self, quote: str | None) -> Located | None:
        if not quote or not quote.strip():
            return None
        exact = self._text.find(quote)
        if exact >= 0 and len(quote.strip()) >= MIN_QUOTE_CHARS:
            return self._located(exact, exact + len(quote))
        parts = [p for p in _ELLIPSIS.split(quote.strip()) if p.strip()]
        if not parts:
            return None
        first = self._find_folded(self._fold(parts[0]))
        if first is None:
            return None
        if len(parts) == 1:
            return self._located(*first)
        folded_start = self._folded.find(self._fold(parts[0]))
        last = self._find_folded(self._fold(parts[-1]), folded_start + 1)
        if last is None or last[1] - first[0] > _MAX_ELLIPSIS_SPAN:
            return None
        return self._located(first[0], last[1])

    def _located(self, start: int, end: int) -> Located:
        return Located(start, end, self._document.page_at(start))

    def contains(self, value: str | None) -> bool:
        """Does `value` appear in the document (case/whitespace-insensitive)?"""
        if not value or not value.strip():
            return False
        return self._find_folded(self._fold(value)) is not None

    def text_at(self, located: Located) -> str:
        return self._text[located.char_start : located.char_end]
