"""Skill gaps and recommendations, derived deterministically from the results."""

from __future__ import annotations

from collections.abc import Sequence

from app.ai.analysis.profile import AtsCheck
from app.ai.analysis.types import (
    ComponentResult,
    GapResult,
    RecommendationResult,
    SkillResult,
)
from app.models.enums import (
    GapType,
    MatchMethod,
    MatchStatus,
    Priority,
    RecommendationCategory,
    RequirementType,
)

_PRIORITY_ORDER = {Priority.HIGH: 0, Priority.MEDIUM: 1, Priority.LOW: 2}


def _gap_for(skill: SkillResult) -> tuple[GapType, Priority, str] | None:
    required = skill.requirement_type is RequirementType.REQUIRED
    if skill.status is MatchStatus.MISSING:
        if required:
            return (
                GapType.MISSING_REQUIRED,
                Priority.HIGH,
                f"The job requires {skill.skill}, and the resume doesn't mention it.",
            )
        return (
            GapType.MISSING_PREFERRED,
            Priority.MEDIUM,
            f"{skill.skill} is a nice-to-have for this job and isn't on the resume.",
        )
    if skill.status is MatchStatus.PARTIAL:
        priority = Priority.MEDIUM if required else Priority.LOW
        if skill.method in (MatchMethod.FAMILY, MatchMethod.SEMANTIC):
            return (
                GapType.PARTIAL,
                priority,
                f"Related experience was found, but {skill.skill} itself isn't shown.",
            )
        return (
            GapType.NEEDS_EVIDENCE,
            priority,
            f"{skill.skill} is listed, but no project or role shows it in use.",
        )
    return None


def find_gaps(skills: Sequence[SkillResult]) -> list[GapResult]:
    found: dict[str, GapResult] = {}
    for index, skill in enumerate(skills):
        gap = _gap_for(skill)
        if gap is None:
            continue
        key = skill.skill.casefold()
        candidate = GapResult(
            skill=skill.skill[:120],
            gap_type=gap[0],
            priority=gap[1],
            why_it_matters=gap[2],
            roadmap_order=index,
        )
        current = found.get(key)
        if current is None or _PRIORITY_ORDER[gap[1]] < _PRIORITY_ORDER[current.priority]:
            found[key] = candidate
    ordered = sorted(found.values(), key=lambda g: (_PRIORITY_ORDER[g.priority], g.roadmap_order))
    return [g.model_copy(update={"roadmap_order": i}) for i, g in enumerate(ordered)]


def recommendations(
    gaps: Sequence[GapResult],
    components: Sequence[ComponentResult],
    ats: Sequence[AtsCheck],
) -> list[RecommendationResult]:
    items: list[RecommendationResult] = []
    for gap in gaps[:8]:
        if gap.gap_type is GapType.NEEDS_EVIDENCE:
            items.append(
                RecommendationResult(
                    category=RecommendationCategory.PROJECTS,
                    priority=gap.priority,
                    title=f"Show {gap.skill} in a project or role",
                    detail=(
                        f"Add a bullet that says what you built with {gap.skill} and the result "
                        "(a number if you have one). Only describe work you actually did."
                    ),
                    related_skill=gap.skill,
                )
            )
        elif gap.gap_type is GapType.PARTIAL:
            items.append(
                RecommendationResult(
                    category=RecommendationCategory.SKILLS,
                    priority=gap.priority,
                    title=f"Bridge to {gap.skill}",
                    detail=(
                        f"You have related experience. Build something small with {gap.skill} so "
                        "you can name it with evidence."
                    ),
                    related_skill=gap.skill,
                )
            )
        else:
            items.append(
                RecommendationResult(
                    category=RecommendationCategory.SKILLS,
                    priority=gap.priority,
                    title=f"Learn {gap.skill}",
                    detail=(
                        f"{gap.why_it_matters} If you already know it, add it with evidence; "
                        "otherwise see the learning roadmap."
                    ),
                    related_skill=gap.skill,
                )
            )
    by_key = {c.key: c for c in components}
    experience = by_key.get("experience")
    if experience and experience.evaluable and (experience.score or 0) < 0.5:
        needed = experience.details.get("years_required")
        items.append(
            RecommendationResult(
                category=RecommendationCategory.EXPERIENCE,
                priority=Priority.MEDIUM,
                title="Strengthen relevant experience",
                detail=(
                    (f"The job asks for about {needed} years. " if needed else "")
                    + "Internships, open-source contributions and freelance work all count: "
                    "list them with dates and concrete outcomes."
                ),
            )
        )
    education = by_key.get("education")
    if education and education.evaluable and (education.score or 0) < 0.7:
        items.append(
            RecommendationResult(
                category=RecommendationCategory.EDUCATION,
                priority=Priority.LOW,
                title="Make your education details explicit",
                detail=(
                    "Write the full degree name, field of study and dates (or expected "
                    "graduation) so they can be matched."
                ),
            )
        )
    for check in ats:
        if not check.passed:
            items.append(
                RecommendationResult(
                    category=RecommendationCategory.ATS
                    if check.key in {"machine_readable", "pages", "length"}
                    else RecommendationCategory.FORMATTING,
                    priority=Priority.MEDIUM if check.key == "machine_readable" else Priority.LOW,
                    title=f"Resume check: {check.key.replace('_', ' ')}",
                    detail=check.tip,
                )
            )
    return sorted(items, key=lambda r: _PRIORITY_ORDER[r.priority])
