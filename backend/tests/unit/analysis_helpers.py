"""Builders for analysis unit tests: a sectioned resume and requirement rows."""

from __future__ import annotations

from app.ai.analysis.evidence import ResumeEvidence, SectionSpan
from app.ai.analysis.types import RequirementInput
from app.ai.skills.taxonomy import get_taxonomy
from app.documents.types import PageSpan
from app.models.enums import SectionType


def resume(sections: list[tuple[SectionType, list[str]]]) -> ResumeEvidence:
    """Resume text with one heading per section; spans cover each section's lines."""
    text = ""
    spans: list[SectionSpan] = []
    for section_type, lines in sections:
        text += section_type.value.upper() + "\n"
        start = len(text)
        text += "\n".join(lines) + "\n\n"
        spans.append(SectionSpan(section_type, start, len(text)))
    return ResumeEvidence(text, spans, [PageSpan(1, 0, len(text))], get_taxonomy())


def req(
    text: str,
    category: str = "required_skill",
    *,
    skill: str | None = None,
    index: int = 0,
    min_years: int | None = None,
) -> RequirementInput:
    return RequirementInput(
        id=f"r{index}-{abs(hash(text)) % 10_000}",
        category=category,
        text=text,
        normalized_skill=skill,
        min_years=min_years,
        order_index=index,
    )
