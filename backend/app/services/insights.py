"""Derived views of a completed analysis: skill-gap report and interview context.

Both are computed from stored analysis rows (no LLM); everything is scoped to the user.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.interview.types import InterviewContext, ProjectRef
from app.ai.learning.roadmap import (
    GapInput,
    MilestonePlan,
    get_catalog,
    plan_roadmap,
    resources_for,
)
from app.ai.skills.taxonomy import get_taxonomy
from app.core.errors import ConflictError, ErrorCode, NotFoundError
from app.models import Analysis, JobDescription, JobRequirement, SkillGap, SkillMatch
from app.models.enums import AnalysisStatus, GapType, MatchStatus, RequirementType
from app.repositories.analyses import AnalysisRepository
from app.repositories.jobs import JobRepository
from app.repositories.resumes import ResumeRepository

_STATUS_RANK = {"matched": 3, "partial": 2, "missing": 1}


@dataclass(slots=True)
class GapView:
    skill: str
    skill_key: str | None
    gap_type: GapType
    priority: str
    why_it_matters: str
    job_evidence: list[str]
    current_status: str
    current_evidence: str
    resources: list[dict[str, Any]]
    project_ideas: list[str]
    estimated_hours: int
    milestones: list[MilestonePlan]


@dataclass(slots=True)
class SkillGapReport:
    analysis: Analysis
    target_role: str | None
    candidate_level: str | None
    existing: list[SkillMatch]
    gaps: list[GapView] = field(default_factory=list)
    catalog_version: str = ""

    def by_type(self, gap_type: GapType) -> list[GapView]:
        return [g for g in self.gaps if g.gap_type is gap_type]


def _skill_keys(name: str) -> list[str]:
    """Taxonomy keys for a stored skill label ("FastAPI or Django" -> both)."""
    taxonomy = get_taxonomy()
    keys = []
    for part in name.split(" or "):
        skill = taxonomy.resolve(part.strip())
        if skill:
            keys.append(skill.key)
    return keys


def candidate_level_of(analysis: Analysis) -> str | None:
    for component in (analysis.score_breakdown or {}).get("components", []):
        if component.get("key") == "experience":
            level = (component.get("details") or {}).get("candidate_level")
            return str(level) if level else None
    return None


class InsightService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def completed_analysis(self, user_id: uuid.UUID, analysis_id: uuid.UUID) -> Analysis:
        analysis = await AnalysisRepository(self._session).get(user_id, analysis_id)
        if analysis is None:
            raise NotFoundError("Analysis not found.")
        if analysis.status is not AnalysisStatus.COMPLETED:
            raise ConflictError(
                "The analysis has not completed yet.", code=ErrorCode.ANALYSIS_IN_PROGRESS
            )
        return analysis

    async def job(self, analysis: Analysis) -> JobDescription | None:
        return await JobRepository(self._session).get(analysis.user_id, analysis.job_description_id)

    async def requirement_texts(
        self, user_id: uuid.UUID, matches: list[SkillMatch]
    ) -> dict[uuid.UUID, str]:
        ids = [m.job_requirement_id for m in matches if m.job_requirement_id]
        if not ids:
            return {}
        rows = await self._session.execute(
            select(JobRequirement.id, JobRequirement.text).where(
                JobRequirement.user_id == user_id, JobRequirement.id.in_(ids)
            )
        )
        return {row[0]: row[1] for row in rows.all()}

    # ------------------------------------------------------------------ skill gaps

    async def skill_gap_report(self, user_id: uuid.UUID, analysis_id: uuid.UUID) -> SkillGapReport:
        analysis = await self.completed_analysis(user_id, analysis_id)
        repo = AnalysisRepository(self._session)
        matches = await repo.matches(user_id, analysis.id)
        gaps = await repo.gaps(user_id, analysis.id)
        job = await self.job(analysis)
        texts = await self.requirement_texts(user_id, matches)
        level = candidate_level_of(analysis)
        report = SkillGapReport(
            analysis=analysis,
            target_role=job.title if job else None,
            candidate_level=level,
            existing=[m for m in matches if m.match_status is MatchStatus.MATCHED],
            catalog_version=get_catalog().version,
        )
        inputs = self.gap_inputs(gaps, matches, texts)
        for gap, inp in zip(gaps, inputs, strict=True):
            plans = plan_roadmap([inp], role=report.target_role, candidate_level=level)
            match = _match_for(gap, matches)
            report.gaps.append(
                GapView(
                    skill=gap.skill,
                    skill_key=inp.skill_key,
                    gap_type=gap.gap_type,
                    priority=gap.priority.value,
                    why_it_matters=gap.why_it_matters or "",
                    job_evidence=list(inp.requirement_texts),
                    current_status=match.match_status.value if match else "missing",
                    current_evidence=plans[0].current_evidence if plans else "",
                    resources=resources_for(gap.skill, inp.skill_key),
                    project_ideas=list(dict.fromkeys(p.project for p in plans)),
                    estimated_hours=sum(p.estimated_hours for p in plans),
                    milestones=plans,
                )
            )
        return report

    @staticmethod
    def gap_inputs(
        gaps: list[SkillGap], matches: list[SkillMatch], texts: dict[uuid.UUID, str]
    ) -> list[GapInput]:
        inputs = []
        for gap in gaps:
            match = _match_for(gap, matches)
            keys = _skill_keys(gap.skill)
            evidence = (match.evidence or [{}])[0] if match and match.evidence else {}
            requirement = (
                texts.get(match.job_requirement_id) if match and match.job_requirement_id else None
            )
            inputs.append(
                GapInput(
                    skill=gap.skill,
                    skill_key=keys[0] if keys else None,
                    gap_type=gap.gap_type,
                    priority=gap.priority,
                    why=gap.why_it_matters or "",
                    requirement_texts=(requirement,) if requirement else (),
                    evidence_quote=evidence.get("quote"),
                    evidence_section=evidence.get("section_type"),
                    related=evidence.get("via"),
                )
            )
        return inputs

    # ------------------------------------------------------------------ interview context

    async def interview_context(
        self, user_id: uuid.UUID, analysis: Analysis, target_role: str | None = None
    ) -> InterviewContext:
        matches = await AnalysisRepository(self._session).matches(user_id, analysis.id)
        job = await self.job(analysis)
        version = await ResumeRepository(self._session).get_version_by_id(
            user_id, analysis.resume_version_id
        )
        parsed: dict[str, Any] = (version.parsed if version else None) or {}
        status: dict[str, str] = {}
        names: dict[str, list[str]] = {"matched": [], "partial": [], "missing": []}
        for m in matches:
            if m.requirement_type is RequirementType.SOFT or m.match_status.value not in names:
                continue
            names[m.match_status.value].append(m.skill)
            for key in _skill_keys(m.skill):
                current = status.get(key)
                if current is None or _STATUS_RANK[m.match_status.value] > _STATUS_RANK[current]:
                    status[key] = m.match_status.value
        projects = [
            ProjectRef(
                name=str(p.get("name"))[:120],
                technologies=[str(t)[:60] for t in (p.get("technologies") or [])][:8],
            )
            for p in (parsed.get("projects") or [])
            if p.get("name")
        ][:6]
        experience = [
            " at ".join(filter(None, [e.get("title"), e.get("organization")]))[:160]
            for e in (parsed.get("experience") or [])
            if e.get("title") or e.get("organization")
        ][:6]
        return InterviewContext(
            target_role=(target_role or (job.title if job else None) or "Software Engineer")[:200],
            company=job.company_name if job else None,
            candidate_level=candidate_level_of(analysis),
            job_level=job.experience_level.value if job else None,
            matched_skills=names["matched"][:20],
            partial_skills=names["partial"][:20],
            missing_skills=names["missing"][:20],
            skill_status=status,
            projects=projects,
            experience=experience,
        )


def _match_for(gap: SkillGap, matches: list[SkillMatch]) -> SkillMatch | None:
    key = gap.skill.casefold()
    found = [m for m in matches if m.skill.casefold() == key]
    if not found:
        return None
    required = [m for m in found if m.requirement_type is RequirementType.REQUIRED]
    return (required or found)[0]
