"""Heading-based resume sectioning on normalized text.

Headings are recognised by a synonym table (case-, punctuation- and
letter-spacing-insensitive, e.g. "W O R K  E X P E R I E N C E"), by DOCX
heading styles, and by the "Skills: Python, SQL" inline form. Text before the
first heading is the contact block. Offsets index into the normalized text, so
evidence can be checked against the stored text exactly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models.enums import SectionType

_SYNONYMS: dict[SectionType, tuple[str, ...]] = {
    SectionType.SUMMARY: (
        "summary",
        "professional summary",
        "career summary",
        "profile",
        "professional profile",
        "about",
        "about me",
        "objective",
        "career objective",
        "overview",
    ),
    SectionType.EDUCATION: (
        "education",
        "academic background",
        "academics",
        "academic details",
        "educational qualifications",
        "educational qualification",
        "qualifications",
        "education and training",
        "academic qualifications",
    ),
    SectionType.EXPERIENCE: (
        "experience",
        "work experience",
        "professional experience",
        "employment",
        "employment history",
        "work history",
        "career history",
        "internships",
        "internship",
        "internship experience",
        "relevant experience",
        "industry experience",
    ),
    SectionType.PROJECTS: (
        "projects",
        "academic projects",
        "personal projects",
        "key projects",
        "selected projects",
        "project experience",
        "projects undertaken",
    ),
    SectionType.SKILLS: (
        "skills",
        "technical skills",
        "key skills",
        "core skills",
        "core competencies",
        "competencies",
        "technologies",
        "tech stack",
        "skills and tools",
        "tools and technologies",
        "technical proficiency",
        "skill set",
        "skillset",
        "areas of expertise",
    ),
    SectionType.CERTIFICATIONS: (
        "certifications",
        "certification",
        "certificates",
        "licenses and certifications",
        "courses",
        "courses and certifications",
        "training",
        "online courses",
    ),
    SectionType.ACHIEVEMENTS: (
        "achievements",
        "awards",
        "honors",
        "honours",
        "accomplishments",
        "awards and achievements",
        "honors and awards",
        "scholarships",
        "awards and honors",
    ),
    SectionType.OTHER: (
        "interests",
        "hobbies",
        "languages",
        "extracurricular activities",
        "extracurriculars",
        "positions of responsibility",
        "leadership",
        "volunteering",
        "volunteer experience",
        "publications",
        "references",
        "activities",
        "co-curricular activities",
        "personal details",
        "declaration",
    ),
}
_LOOKUP = {name: kind for kind, names in _SYNONYMS.items() for name in names}
# Letter-spaced headings lose their word gaps in normalization ("W O R K H I S T O R Y").
_COMPACT_LOOKUP = {name.replace(" ", ""): kind for name, kind in _LOOKUP.items()}
# Inline "Label: values" lines with these labels are sub-labels inside a section
# (e.g. "Languages: Python, Java" under Skills), not new sections.
_NOT_INLINE_HEADINGS = {"languages", "technologies", "tools", "frameworks", "interests"}
_MAX_HEADING_CHARS = 48
_LETTER_SPACED = re.compile(r"^(?:\w ){2,}\w$")
_INLINE = re.compile(r"^([A-Za-z &/]{3,40})\s*[:\-–—]\s+(\S.*)$")


def _canonical(line: str) -> str:
    text = line.strip().strip("•:-–—|#*_ ").strip()
    text = text.lower().replace("&", "and")
    text = re.sub(r"[^\w\s/-]", "", text)
    return re.sub(r"\s+", " ", text).strip()


@dataclass(slots=True)
class Section:
    section_type: SectionType
    heading_raw: str | None
    char_start: int  # start of the content (after the heading line)
    char_end: int
    content: str


@dataclass(slots=True)
class _Heading:
    kind: SectionType
    raw: str
    line_start: int
    content_start: int


def _classify(line: str, hints: set[str]) -> tuple[SectionType, bool] | None:
    """(section type, is_inline) if the line is a heading."""
    stripped = line.strip()
    if not stripped or len(stripped) > 200:
        return None
    canonical = _canonical(stripped)
    if len(stripped) <= _MAX_HEADING_CHARS and canonical in _LOOKUP:
        return _LOOKUP[canonical], False
    if len(stripped) <= _MAX_HEADING_CHARS * 2 and _LETTER_SPACED.match(canonical):
        compact = canonical.replace(" ", "")
        if compact in _COMPACT_LOOKUP:
            return _COMPACT_LOOKUP[compact], False
    inline = _INLINE.match(stripped)
    if inline:
        label = _canonical(inline.group(1))
        if label in _LOOKUP and label not in _NOT_INLINE_HEADINGS:
            return _LOOKUP[label], True
    if stripped in hints and len(stripped) <= _MAX_HEADING_CHARS:
        return SectionType.OTHER, False
    return None


def split_sections(text: str, heading_hints: list[str] | None = None) -> list[Section]:
    hints = {h.strip() for h in heading_hints or [] if h.strip()}
    headings: list[_Heading] = []
    offset = 0
    for line in text.split("\n"):
        found = _classify(line, hints)
        if found is not None:
            kind, inline = found
            if inline:
                match = _INLINE.match(line.strip())
                assert match is not None
                content_start = offset + line.index(match.group(2))
                headings.append(_Heading(kind, match.group(1).strip(), offset, content_start))
            else:
                headings.append(_Heading(kind, line.strip(), offset, offset + len(line) + 1))
        offset += len(line) + 1

    sections: list[Section] = []
    first_start = headings[0].line_start if headings else len(text)
    preamble = text[:first_start].strip()
    if preamble:
        start = text.index(preamble)
        sections.append(
            Section(
                SectionType.CONTACT if headings else SectionType.OTHER,
                None,
                start,
                start + len(preamble),
                preamble,
            )
        )
    for index, heading in enumerate(headings):
        end = headings[index + 1].line_start if index + 1 < len(headings) else len(text)
        start = min(heading.content_start, end)
        raw_content = text[start:end]
        content = raw_content.strip()
        if content:
            start += raw_content.index(content)
        sections.append(Section(heading.kind, heading.raw, start, start + len(content), content))
    return sections
