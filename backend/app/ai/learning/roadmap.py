"""Deterministic learning plan from an analysis' skill gaps.

Content comes from the curated catalog (catalog.yaml), personalized with the target
role, the gap type and the candidate's level. No LLM is involved, so no resource,
course or link can be invented: links are official documentation that resolved when
the catalog was checked; anything else is offered as a search suggestion.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from app.ai.skills.taxonomy import get_taxonomy
from app.models.enums import GapType, MilestoneLevel, Priority

_PATH = Path(__file__).with_name("catalog.yaml")
_LEVEL_FACTOR = {"intern": 1.25, "entry": 1.15, "mid": 1.0, "senior": 0.85, "lead": 0.8}
_TRACK_FACTOR = {"language": 1.2, "ml": 1.3, "devops": 1.0, "llm": 1.0, "general": 0.8}


@dataclass(frozen=True, slots=True)
class Catalog:
    version: str
    docs_checked_on: str
    hours: dict[str, int]
    tracks: dict[str, dict[str, dict[str, Any]]]
    families: dict[str, str]
    keys: dict[str, str]
    docs: dict[str, dict[str, str]]


@lru_cache(maxsize=1)
def get_catalog() -> Catalog:
    data = yaml.safe_load(_PATH.read_text(encoding="utf-8"))
    return Catalog(
        version=str(data["version"]),
        docs_checked_on=str(data["docs_checked_on"]),
        hours=data["hours"],
        tracks=data["tracks"],
        families=data["kinds"]["families"],
        keys=data["kinds"]["keys"],
        docs=data["docs"],
    )


@dataclass(frozen=True, slots=True)
class GapInput:
    skill: str
    skill_key: str | None
    gap_type: GapType
    priority: Priority
    why: str
    requirement_texts: tuple[str, ...] = ()
    evidence_quote: str | None = None
    evidence_section: str | None = None
    related: str | None = None  # the sibling / related skill the resume shows


class MilestonePlan(BaseModel):
    skill: str
    skill_key: str | None
    level: MilestoneLevel
    priority: Priority
    title: str
    objectives: list[str]
    current_evidence: str
    reason: str
    exercises: list[str]
    project: str
    estimated_hours: int = Field(ge=1, le=500)
    resources: list[dict[str, Any]]


def track_for(key: str | None) -> str:
    catalog = get_catalog()
    if key is None:
        return "general"
    if key in catalog.keys:
        return catalog.keys[key]
    skill = get_taxonomy().skills.get(key)
    if skill and skill.family and skill.family in catalog.families:
        return catalog.families[skill.family]
    return "general"


def resources_for(skill: str, key: str | None) -> list[dict[str, Any]]:
    catalog = get_catalog()
    doc = catalog.docs.get(key or "")
    if doc:
        return [
            {
                "title": doc["title"],
                "url": doc["url"],
                "kind": "official_documentation",
                "checked_on": catalog.docs_checked_on,
            }
        ]
    return [
        {
            "title": f'Search for the official "{skill}" documentation or getting-started guide',
            "url": None,
            "kind": "search_suggestion",
            "checked_on": None,
        }
    ]


def levels_for(gap_type: GapType, priority: Priority) -> list[MilestoneLevel]:
    """Missing: start from the beginning. Listed only: show it in use. Related: bridge."""
    b, i, a = MilestoneLevel.BEGINNER, MilestoneLevel.INTERMEDIATE, MilestoneLevel.ADVANCED
    if gap_type is GapType.MISSING_REQUIRED:
        return [b, i, a]
    if gap_type is GapType.MISSING_PREFERRED:
        return [b, i]
    if gap_type is GapType.NEEDS_EVIDENCE:
        return [i, a] if priority is not Priority.LOW else [i]
    return [b, i]  # partial: related experience exists


def hours_for(level: MilestoneLevel, track: str, candidate_level: str | None, gap: GapType) -> int:
    base = get_catalog().hours[level.value]
    factor = _TRACK_FACTOR.get(track, 1.0) * _LEVEL_FACTOR.get(candidate_level or "", 1.0)
    if gap is GapType.PARTIAL and level is MilestoneLevel.BEGINNER:
        factor *= 0.5  # bridging from a related skill
    return max(1, min(500, round(base * factor)))


def current_evidence(gap: GapInput) -> str:
    if gap.gap_type is GapType.NEEDS_EVIDENCE and gap.evidence_quote:
        where = f" in your {gap.evidence_section} section" if gap.evidence_section else ""
        return f'Listed{where} ("{gap.evidence_quote[:160]}"), but not shown in a project or role.'
    if gap.gap_type is GapType.PARTIAL:
        if gap.related:
            return f"Not named on your resume; you show the related {gap.related}."
        return "Not named on your resume; related work was found."
    return "Not found on your resume."


def plan_roadmap(
    gaps: list[GapInput], *, role: str | None, candidate_level: str | None
) -> list[MilestonePlan]:
    catalog = get_catalog()
    plans: list[MilestonePlan] = []
    for gap in gaps:
        track = track_for(gap.skill_key)
        values = {
            "skill": gap.skill,
            "role": role or "target",
            "related": gap.related or "your existing stack",
        }
        reason = gap.why
        if gap.requirement_texts:
            reason += ' Job description: "' + gap.requirement_texts[0][:240] + '".'
        for level in levels_for(gap.gap_type, gap.priority):
            content = catalog.tracks[track][level.value]
            plans.append(
                MilestonePlan(
                    skill=gap.skill,
                    skill_key=gap.skill_key,
                    level=level,
                    priority=gap.priority,
                    title=content["title"].format(**values)[:200],
                    objectives=[o.format(**values) for o in content["objectives"]],
                    current_evidence=current_evidence(gap),
                    reason=reason,
                    exercises=[e.format(**values) for e in content["exercises"]],
                    project=content["project"].format(**values),
                    estimated_hours=hours_for(level, track, candidate_level, gap.gap_type),
                    resources=resources_for(gap.skill, gap.skill_key),
                )
            )
    order = {MilestoneLevel.BEGINNER: 0, MilestoneLevel.INTERMEDIATE: 1, MilestoneLevel.ADVANCED: 2}
    priority = {Priority.HIGH: 0, Priority.MEDIUM: 1, Priority.LOW: 2}
    # Stable: within a level, keep the gap order (already by priority, then JD order).
    return sorted(plans, key=lambda p: (order[p.level], priority[p.priority]))
