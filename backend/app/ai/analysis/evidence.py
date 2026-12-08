"""Resume evidence index: where each skill appears, line by line, with offsets.

Built directly from the normalized resume text and its sections, so every quote
is a verbatim substring (`text[char_start:char_end] == quote`). Extraction
output from the LLM is not needed to decide a match; it cannot invent evidence.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from app.ai.analysis.types import EvidenceItem, EvidenceStrength
from app.ai.skills.taxonomy import Taxonomy
from app.documents.types import PageSpan
from app.models.enums import SectionType
from app.repositories.chunks import term_pattern

DEMONSTRATED_SECTIONS = frozenset(
    {
        SectionType.EXPERIENCE,
        SectionType.PROJECTS,
        SectionType.CERTIFICATIONS,
        SectionType.ACHIEVEMENTS,
    }
)
_SKIP = frozenset({SectionType.CONTACT})
MAX_QUOTE = 300
_BULLET = re.compile(r"^[\s•\-*▪●◦\u2013]+")


@dataclass(frozen=True, slots=True)
class SectionSpan:
    section_type: SectionType
    char_start: int
    char_end: int


@dataclass(frozen=True, slots=True)
class Line:
    start: int
    end: int
    section_type: SectionType | None
    page: int | None

    @property
    def strength(self) -> EvidenceStrength:
        return "demonstrated" if self.section_type in DEMONSTRATED_SECTIONS else "listed"


def _page_at(pages: list[PageSpan], offset: int) -> int | None:
    for span in pages:
        if span.char_start <= offset < span.char_end:
            return span.number
    return None


class ResumeEvidence:
    def __init__(
        self,
        text: str,
        sections: list[SectionSpan],
        pages: list[PageSpan],
        taxonomy: Taxonomy,
    ) -> None:
        self.text = text
        self._taxonomy = taxonomy
        self.lines = self._lines(text, sections, pages)
        self.section_types = {s.section_type for s in sections}
        self._folded = " ".join(text.casefold().split())
        self._by_skill: dict[str, list[EvidenceItem]] = defaultdict(list)
        for line in self.lines:
            content = text[line.start : line.end]
            for mention in taxonomy.find(content):
                self._by_skill[mention.key].append(self._item(line, mention.surface))

    @staticmethod
    def _lines(text: str, sections: list[SectionSpan], pages: list[PageSpan]) -> list[Line]:
        lines: list[Line] = []
        ordered = sorted(sections, key=lambda s: s.char_start)
        for section in ordered:
            if section.section_type in _SKIP:
                continue
            position = section.char_start
            for raw in text[section.char_start : section.char_end].split("\n"):
                start, end = position, position + len(raw)
                position = end + 1
                # Trim bullets and whitespace so the quote is the meaningful part.
                lead = _BULLET.match(raw)
                if lead:
                    start += lead.end()
                while end > start and text[end - 1].isspace():
                    end -= 1
                if end - start >= 2:
                    lines.append(Line(start, end, section.section_type, _page_at(pages, start)))
        return lines

    def _item(self, line: Line, via: str | None = None) -> EvidenceItem:
        end = min(line.end, line.start + MAX_QUOTE)
        return EvidenceItem(
            quote=self.text[line.start : end],
            section_type=line.section_type.value if line.section_type else None,
            char_start=line.start,
            char_end=end,
            page=line.page,
            strength=line.strength,
            via=via,
        )

    def for_skill(self, key: str) -> list[EvidenceItem]:
        return list(self._by_skill.get(key, []))

    def for_term(self, term: str) -> list[EvidenceItem]:
        """Lines containing `term` as a whole term (for skills the taxonomy doesn't know)."""
        pattern = term_pattern(term)
        return [
            self._item(line)
            for line in self.lines
            if pattern.search(self.text[line.start : line.end])
        ]

    def lines_in(self, section_type: SectionType) -> list[Line]:
        return [line for line in self.lines if line.section_type is section_type]

    def verify(self, quote: str) -> bool:
        """True if `quote` occurs in the resume (whitespace- and case-insensitive)."""
        needle = " ".join(quote.casefold().split())
        return bool(needle) and needle in self._folded
