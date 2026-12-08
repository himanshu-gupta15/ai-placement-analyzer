"""Deterministic experience, project, education and ATS assessments.

Each function returns a `ComponentResult` with a 0..1 score (or
`evaluable=False` when the job description gives nothing to compare against),
plus the facts behind it in `details`, so every number can be explained.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.ai.analysis.evidence import ResumeEvidence
from app.ai.analysis.types import ComponentResult, RequirementInput, SkillResult
from app.models.enums import ExperienceLevel, MatchStatus, RequirementType, SectionType

# ----------------------------------------------------------------------------- dates

_MONTHS = {
    m: i + 1
    for i, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ]
    )
    for m in names
}
_PRESENT = re.compile(r"\b(present|current|now|ongoing|till date|to date)\b", re.IGNORECASE)
_MONTH_YEAR = re.compile(r"\b([a-z]{3,9})\.?\s*,?\s*((?:19|20)\d{2})\b", re.IGNORECASE)
_NUMERIC = re.compile(r"\b(\d{1,2})\s*[/\-.]\s*((?:19|20)\d{2})\b")
_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")
_YEARS_REQUIRED = re.compile(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years?|yrs?)\b", re.I)


def parse_month(value: str | None, *, today: date, end: bool) -> date | None:
    """A resume date ("May 2024", "05/2024", "2024", "Present") as the first of a month."""
    if not value or not value.strip():
        return None
    if _PRESENT.search(value):
        return date(today.year, today.month, 1)
    match = _MONTH_YEAR.search(value)
    if match and match.group(1).casefold() in _MONTHS:
        return date(int(match.group(2)), _MONTHS[match.group(1).casefold()], 1)
    match = _NUMERIC.search(value)
    if match and 1 <= int(match.group(1)) <= 12:
        return date(int(match.group(2)), int(match.group(1)), 1)
    match = _YEAR.search(value)
    if match:
        return date(int(match.group(1)), 12 if end else 1, 1)
    return None


def _months(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


@dataclass(frozen=True, slots=True)
class Role:
    title: str
    start: date
    end: date
    internship: bool


_INTERN = re.compile(r"\b(intern|internship|trainee|apprentice|teaching assistant)\b", re.I)


def roles_from(parsed: dict[str, Any], today: date) -> list[Role]:
    roles = []
    for entry in parsed.get("experience") or []:
        start = parse_month(entry.get("start_date"), today=today, end=False)
        end = (
            date(today.year, today.month, 1)
            if entry.get("is_current")
            else parse_month(entry.get("end_date"), today=today, end=True)
        )
        if start is None or end is None or end < start or start > today:
            continue
        title = " ".join(filter(None, [entry.get("title"), entry.get("employment_type")]))
        roles.append(Role(title or "", start, min(end, today), bool(_INTERN.search(title))))
    return roles


def experience_years(roles: list[Role]) -> tuple[float, float]:
    """(all experience, full-time experience) in years; overlapping roles counted once."""

    def merged(items: list[Role]) -> float:
        spans = sorted((r.start, r.end) for r in items)
        total = 0
        current: list[date] | None = None
        for start, end in spans:
            if current and start <= current[1]:
                current[1] = max(current[1], end)
            else:
                if current:
                    total += _months(current[0], current[1])
                current = [start, end]
        if current:
            total += _months(current[0], current[1])
        return round(total / 12, 2)

    return merged(roles), merged([r for r in roles if not r.internship])


_LEVEL_RANK = {
    ExperienceLevel.INTERN: 0,
    ExperienceLevel.ENTRY: 1,
    ExperienceLevel.MID: 2,
    ExperienceLevel.SENIOR: 3,
    ExperienceLevel.LEAD: 4,
}


def level_for_years(years: float) -> ExperienceLevel:
    if years < 0.5:
        return ExperienceLevel.INTERN
    if years < 2.5:
        return ExperienceLevel.ENTRY
    if years < 5.5:
        return ExperienceLevel.MID
    if years < 9:
        return ExperienceLevel.SENIOR
    return ExperienceLevel.LEAD


def required_years(requirements: list[RequirementInput]) -> int | None:
    values = [r.min_years for r in requirements if r.min_years is not None]
    for r in requirements:
        if r.category == "experience" and r.min_years is None:
            match = _YEARS_REQUIRED.search(r.text)
            if match:
                values.append(int(match.group(1)))
    return max(values) if values else None


def _weighted(parts: dict[str, tuple[float, float | None]]) -> float | None:
    available = {k: (w, v) for k, (w, v) in parts.items() if v is not None}
    total = sum(w for w, _ in available.values())
    if not total:
        return None
    return sum(w * v for w, v in available.values() if v is not None) / total


def _share_with_evidence(skills: list[SkillResult], section: SectionType) -> float | None:
    evaluable = [
        s
        for s in skills
        if s.requirement_type is RequirementType.REQUIRED
        and s.status is not MatchStatus.UNVERIFIABLE
    ]
    if not evaluable:
        return None
    shown = [
        s
        for s in evaluable
        if any(e.section_type == section.value and e.strength != "semantic" for e in s.evidence)
    ]
    return len(shown) / len(evaluable)


def assess_experience(
    parsed: dict[str, Any],
    requirements: list[RequirementInput],
    job_level: ExperienceLevel | None,
    skills: list[SkillResult],
    today: date,
) -> ComponentResult:
    roles = roles_from(parsed, today)
    total, full_time = experience_years(roles)
    needed = required_years(requirements)
    # Internships count half towards a years requirement.
    counted = round(full_time + 0.5 * (total - full_time), 2)
    years_fit = min(1.0, counted / needed) if needed else None
    candidate_level = level_for_years(counted)
    seniority_fit: float | None = None
    if job_level and job_level is not ExperienceLevel.UNSPECIFIED:
        gap = _LEVEL_RANK[job_level] - _LEVEL_RANK[candidate_level]
        seniority_fit = 1.0 if gap <= 0 else max(0.0, 1.0 - 0.35 * gap)
    relevance = _share_with_evidence(skills, SectionType.EXPERIENCE)
    if needed is None and seniority_fit is None:
        # Without a stated requirement, only relevance is meaningful.
        score = relevance
    else:
        score = _weighted(
            {
                "years": (0.5, years_fit),
                "seniority": (0.2, seniority_fit),
                "relevance": (0.3, relevance),
            }
        )
    return ComponentResult(
        key="experience",
        label="Experience",
        weight=0,
        evaluable=score is not None,
        score=None if score is None else round(score, 4),
        details={
            "roles_counted": len(roles),
            "years_total": total,
            "years_full_time": full_time,
            "years_counted": counted,
            "years_required": needed,
            "candidate_level": candidate_level.value,
            "job_level": job_level.value if job_level else None,
            "years_fit": None if years_fit is None else round(years_fit, 4),
            "seniority_fit": seniority_fit,
            "skills_shown_in_experience": None if relevance is None else round(relevance, 4),
        },
        note=None if score is not None else "The job description states no experience requirement.",
    )


def assess_projects(parsed: dict[str, Any], skills: list[SkillResult]) -> ComponentResult:
    projects = [p for p in (parsed.get("projects") or []) if p.get("name") or p.get("description")]
    detailed = [p for p in projects if p.get("technologies") or p.get("description")]
    presence = min(1.0, len(detailed) / 2)
    share = _share_with_evidence(skills, SectionType.PROJECTS)
    score = presence if share is None else 0.7 * share + 0.3 * presence
    return ComponentResult(
        key="projects",
        label="Projects",
        weight=0,
        evaluable=True,
        score=round(score, 4),
        details={
            "projects": len(projects),
            "projects_with_detail": len(detailed),
            "required_skills_shown_in_projects": None if share is None else round(share, 4),
        },
    )


# ----------------------------------------------------------------------------- education

_DEGREE_LEVELS: list[tuple[int, re.Pattern[str]]] = [
    (4, re.compile(r"\b(ph\.?\s?d|doctorate|doctoral)\b", re.I)),
    (
        3,
        re.compile(
            r"\b(master'?s?|m\.?\s?tech|m\.?\s?e\b|m\.?\s?sc|m\.?\s?s\b|mca|mba|post\s?graduate)",
            re.I,
        ),
    ),
    (
        2,
        re.compile(
            r"\b(bachelor'?s?|b\.?\s?tech|b\.?\s?e\b|b\.?\s?sc|b\.?\s?s\b|bca|undergraduate|"
            r"degree|graduate)",
            re.I,
        ),
    ),
    (1, re.compile(r"\b(diploma|associate'?s?)\b", re.I)),
]
_FIELDS = {
    "computer science": ("computer science", "cse", "computer engineering", "computing"),
    "information technology": ("information technology", "it ", "information systems"),
    "engineering": ("engineering", "b.tech", "b.e", "m.tech"),
    "mathematics": ("mathematics", "maths", "statistics"),
    "data science": ("data science", "analytics"),
    "electronics": ("electronics", "electrical", "ece", "eee"),
}


def degree_level(text: str) -> int | None:
    for level, pattern in _DEGREE_LEVELS:
        if pattern.search(text):
            return level
    return None


def _fields(text: str) -> set[str]:
    folded = f" {text.casefold()} "
    return {name for name, terms in _FIELDS.items() if any(t in folded for t in terms)}


def assess_education(
    parsed: dict[str, Any], requirements: list[RequirementInput]
) -> ComponentResult:
    asks = [r for r in requirements if r.category == "education"]
    if not asks:
        return ComponentResult(
            key="education",
            label="Education",
            weight=0,
            evaluable=False,
            score=None,
            note="The job description states no education requirement.",
        )
    ask_text = " ".join(r.text for r in asks)
    needed_level = degree_level(ask_text) or 2
    needed_fields = _fields(ask_text)
    related_ok = bool(re.search(r"related|equivalent|similar|stem|technical", ask_text, re.I))
    degrees = []
    for entry in parsed.get("education") or []:
        text = " ".join(filter(None, [entry.get("degree"), entry.get("field_of_study")]))
        level = degree_level(text)
        if level is not None:
            degrees.append((level, _fields(text), text))
    if not degrees:
        score = 0.0
        best_text = None
        level_fit = field_fit = 0.0
    else:
        best = max(degrees, key=lambda d: (d[0], len(d[1] & needed_fields)))
        best_text = best[2]
        level_fit = 1.0 if best[0] >= needed_level else (0.5 if best[0] == needed_level - 1 else 0)
        if not needed_fields:
            field_fit = 1.0
        elif best[1] & needed_fields:
            field_fit = 1.0
        elif related_ok and best[1]:
            field_fit = 0.75
        else:
            field_fit = 0.25 if related_ok else 0.0
        score = level_fit * (0.7 + 0.3 * field_fit)
    return ComponentResult(
        key="education",
        label="Education",
        weight=0,
        evaluable=True,
        score=round(score, 4),
        details={
            "required_level": needed_level,
            "required_fields": sorted(needed_fields),
            "related_fields_accepted": related_ok,
            "best_degree": best_text,
            "level_fit": level_fit,
            "field_fit": field_fit,
        },
    )


# ----------------------------------------------------------------------------- ATS

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?:\+?\d[\d\s().-]{8,}\d)")


@dataclass(frozen=True, slots=True)
class AtsCheck:
    key: str
    passed: bool
    tip: str


def ats_checks(
    text: str,
    evidence: ResumeEvidence,
    page_count: int | None,
    metadata: dict[str, Any],
) -> list[AtsCheck]:
    sections = evidence.section_types
    words = len(text.split())
    document = (metadata.get("text") or {}).get("document") or {}
    bullets = sum(
        1 for line in text.split("\n") if re.match(r"^\s*(?:[•\-*▪●◦\u2013]|\d+[.)])\s+", line)
    )
    return [
        AtsCheck("email", bool(_EMAIL.search(text)), "Add an email address near the top."),
        AtsCheck("phone", bool(_PHONE.search(text)), "Add a phone number near the top."),
        AtsCheck(
            "experience_or_projects",
            bool({SectionType.EXPERIENCE, SectionType.PROJECTS} & sections),
            "Add an 'Experience' or 'Projects' section with a standard heading.",
        ),
        AtsCheck(
            "education", SectionType.EDUCATION in sections, "Add an 'Education' section heading."
        ),
        AtsCheck("skills", SectionType.SKILLS in sections, "Add a 'Skills' section heading."),
        AtsCheck(
            "length",
            200 <= words <= 1200,
            "Aim for one or two pages (roughly 300 to 900 words)."
            if words > 1200
            else "Add more detail: the resume is very short.",
        ),
        AtsCheck(
            "pages",
            page_count is None or page_count <= 2,
            "Keep the resume to at most two pages.",
        ),
        AtsCheck(
            "machine_readable",
            not document.get("ocr_pages") and not document.get("scanned_pages"),
            "Export the resume as a text PDF (not a scan or image) so ATS systems can read it.",
        ),
        AtsCheck(
            "bullets",
            bullets >= 3,
            "Use bullet points to describe what you did in each role and project.",
        ),
    ]


def assess_ats(checks: list[AtsCheck]) -> ComponentResult:
    passed = sum(1 for c in checks if c.passed)
    return ComponentResult(
        key="ats",
        label="ATS readability",
        weight=0,
        evaluable=True,
        score=round(passed / len(checks), 4),
        details={"checks": {c.key: c.passed for c in checks}},
    )
