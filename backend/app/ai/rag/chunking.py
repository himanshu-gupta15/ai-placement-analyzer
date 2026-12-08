"""Section-aware chunking of normalized document text.

Chunks are slices of the normalized text (`content == text[char_start:char_end]`),
so every retrieved chunk can be traced back to exact offsets and pages.

Strategy ``section`` (default):
* chunks never cross section boundaries;
* in experience / projects / education sections each entry (a title line and
  its bullets) is kept whole when it fits, and entries are packed together up
  to ``CHUNK_SIZE``;
* other sections are packed line by line;
* only text that cannot fit (a single huge entry or line) is split with
  LangChain's `RecursiveCharacterTextSplitter`, with ``CHUNK_OVERLAP``.

Strategy ``recursive`` splits the whole text with the recursive splitter.

What gets *embedded* is the chunk prefixed with its section name
(`embedding_text`), so "Python" in a skills list and "Python" in a project are
distinguishable even when the chunk itself is short.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.core.config import ChunkingStrategy
from app.documents.types import PageSpan
from app.models.enums import SectionType

_ENTRY_SECTIONS = {SectionType.EXPERIENCE, SectionType.PROJECTS, SectionType.EDUCATION}
_BULLET = re.compile(r"^\s*(?:•|-|\*|\d+[.)])\s+")
_JOB_HEADINGS = re.compile(
    r"^(about (?:the |this )?(?:role|job|team|company|us)|(?:key |your |core )?"
    r"responsibilities|what you['\u2019]ll do|what you will do|the role|duties|"
    r"(?:minimum |basic |preferred |required )?(?:requirements|qualifications)|"
    r"what we['\u2019]re looking for|who you are|must have|must-haves|skills(?: required)?|"
    r"nice[- ]to[- ]have(?:s)?|bonus(?: points)?|good to have|preferred skills|"
    r"benefits|perks|what we offer|compensation|education|experience|tech stack|tools|"
    r"location|how to apply)\s*:?$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class SectionSpan:
    char_start: int
    char_end: int
    section_type: SectionType | None
    name: str | None


@dataclass(slots=True)
class Chunk:
    index: int
    content: str
    char_start: int
    char_end: int
    section_type: SectionType | None
    section_name: str | None
    page_start: int | None
    page_end: int | None
    # The entry header ("Backend Intern | Brightpath | 2024") when this chunk is
    # a later piece of a split entry: embedded with the chunk, not part of it.
    context: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)

    @property
    def embedding_text(self) -> str:
        body = f"{self.context}\n{self.content}" if self.context else self.content
        return f"{self.section_name}: {body}" if self.section_name else body


@dataclass(frozen=True, slots=True)
class ChunkingResult:
    chunks: list[Chunk]
    duplicates_skipped: int


def _page_at(spans: list[PageSpan], offset: int) -> int | None:
    for span in spans:
        if span.char_start <= offset < span.char_end:
            return span.number
    return spans[-1].number if spans else None


def _line_spans(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """(start, end) of each non-empty line inside text[start:end]."""
    spans = []
    position = start
    for line in text[start:end].split("\n"):
        line_end = position + len(line)
        if line.strip():
            spans.append((position, line_end))
        position = line_end + 1
    return spans


def _entries(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Group lines into entries: a non-bullet line after bullets starts a new entry."""
    entries: list[list[int]] = []
    previous_bullet = False
    for line_start, line_end in _line_spans(text, start, end):
        is_bullet = bool(_BULLET.match(text[line_start:line_end]))
        if not entries or (not is_bullet and previous_bullet):
            entries.append([line_start, line_end])
        else:
            entries[-1][1] = line_end
        previous_bullet = is_bullet
    return [(a, b) for a, b in entries]


def _context_line(text: str, unit_start: int, piece_start: int) -> str | None:
    """The last non-bullet line of the entry before `piece_start` (its header)."""
    header = None
    for line_start, line_end in _line_spans(text, unit_start, piece_start):
        line = text[line_start:line_end]
        if not _BULLET.match(line):
            header = " ".join(line.split())[:160]
    return header


def detect_job_sections(text: str) -> list[SectionSpan]:
    """Split a job description at its headings ("Responsibilities", "Nice to have", ...)."""
    lines = _line_spans(text, 0, len(text))
    starts: list[tuple[int, str]] = []
    for i, (line_start, line_end) in enumerate(lines):
        line = text[line_start:line_end].strip()
        next_is_bullet = i + 1 < len(lines) and bool(
            _BULLET.match(text[lines[i + 1][0] : lines[i + 1][1]])
        )
        looks_like_heading = _JOB_HEADINGS.match(line) or (
            next_is_bullet
            and len(line) <= 60
            and not _BULLET.match(line)
            and not line.endswith((".", ","))
        )
        if looks_like_heading and i > 0:
            starts.append((line_start, line.rstrip(":").strip()))
    spans: list[SectionSpan] = []
    boundaries = [(0, None), *starts]
    for n, (start, name) in enumerate(boundaries):
        end = boundaries[n + 1][0] if n + 1 < len(boundaries) else len(text)
        if text[start:end].strip():
            spans.append(SectionSpan(start, end, None, name or "Overview"))
    return spans


class Chunker:
    def __init__(
        self,
        *,
        chunk_size: int,
        chunk_overlap: int,
        strategy: ChunkingStrategy = ChunkingStrategy.SECTION,
    ) -> None:
        self._size = chunk_size
        self._strategy = strategy
        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            add_start_index=True,
            separators=["\n\n", "\n", ". ", "; ", ", ", " ", ""],
        )

    def chunk(
        self, text: str, sections: list[SectionSpan], pages: list[PageSpan]
    ) -> ChunkingResult:
        pieces: list[tuple[int, int, SectionSpan | None, str | None]]
        if self._strategy is ChunkingStrategy.RECURSIVE or not sections:
            pieces = [(s, e, None, None) for s, e in self._split(text, 0, len(text))]
        else:
            pieces = []
            for span in sorted(sections, key=lambda s: s.char_start):
                for start, end, context in self._section_pieces(text, span):
                    pieces.append((start, end, span, context))

        chunks: list[Chunk] = []
        seen: set[str] = set()
        duplicates = 0
        for start, end, section, context in pieces:
            # Trim surrounding whitespace so offsets point at real text.
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            content = text[start:end]
            key = " ".join(content.casefold().split())
            if not key:
                continue
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            chunks.append(
                Chunk(
                    index=len(chunks),
                    content=content,
                    char_start=start,
                    char_end=end,
                    section_type=section.section_type if section else None,
                    section_name=section.name if section else None,
                    page_start=_page_at(pages, start),
                    page_end=_page_at(pages, max(end - 1, start)),
                    context=context,
                )
            )
        return ChunkingResult(chunks, duplicates)

    def _section_pieces(self, text: str, section: SectionSpan) -> list[tuple[int, int, str | None]]:
        """Pack whole entries (or lines) up to the size limit; split only oversize ones."""
        entries = section.section_type in _ENTRY_SECTIONS
        if entries:
            units = _entries(text, section.char_start, section.char_end)
        else:
            units = _line_spans(text, section.char_start, section.char_end)
        pieces: list[tuple[int, int, str | None]] = []
        current: list[int] | None = None
        for start, end in units:
            if end - start > self._size:
                if current:
                    pieces.append((current[0], current[1], None))
                    current = None
                for piece_start, piece_end in self._split(text, start, end):
                    context = _context_line(text, start, piece_start) if entries else None
                    pieces.append((piece_start, piece_end, context))
            elif current and end - current[0] <= self._size:
                current[1] = end
            else:
                if current:
                    pieces.append((current[0], current[1], None))
                current = [start, end]
        if current:
            pieces.append((current[0], current[1], None))
        return pieces

    def _split(self, text: str, start: int, end: int) -> list[tuple[int, int]]:
        piece = text[start:end]
        result = []
        for document in self._splitter.create_documents([piece]):
            offset = int(document.metadata["start_index"])
            result.append((start + offset, start + offset + len(document.page_content)))
        return result
