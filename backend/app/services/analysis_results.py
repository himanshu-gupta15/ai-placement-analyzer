"""Write an analysis' results in the caller's transaction (all rows or none)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from app.ai.analysis.narrative import NARRATIVE_VERSION, AnalysisNarrative
from app.ai.analysis.types import GapResult, RecommendationResult, ScoreResult, SkillResult
from app.ai.scoring.engine import DEFAULT_WEIGHTS
from app.ai.skills.taxonomy import get_taxonomy
from app.core.clock import utcnow
from app.models import Analysis, Recommendation, SkillGap, SkillMatch
from app.models.enums import AnalysisStatus
from app.repositories.analyses import AnalysisRepository


async def persist_results(
    repo: AnalysisRepository,
    analysis: Analysis,
    *,
    skills: list[SkillResult],
    gaps: list[GapResult],
    recommendations: list[RecommendationResult],
    score: ScoreResult,
    narrative: AnalysisNarrative,
    narrative_source: str,
    narrative_model: str | None,
    ats: list[dict[str, Any]],
    degraded_steps: list[str],
    evidence_dropped: int,
) -> None:
    matches = [
        SkillMatch(
            analysis_id=analysis.id,
            user_id=analysis.user_id,
            job_requirement_id=uuid.UUID(s.requirement_id) if s.requirement_id else None,
            skill=s.skill[:120],
            requirement_type=s.requirement_type,
            match_status=s.status,
            match_method=s.method,
            evidence=[e.model_dump(mode="json") for e in s.evidence],
            similarity=s.similarity,
            explanation=s.reason,
        )
        for s in skills
    ]
    gap_rows = [
        SkillGap(
            analysis_id=analysis.id,
            user_id=analysis.user_id,
            skill=g.skill[:120],
            gap_type=g.gap_type,
            priority=g.priority,
            why_it_matters=g.why_it_matters,
            roadmap_order=g.roadmap_order,
        )
        for g in gaps
    ]
    rec_rows = [
        Recommendation(
            analysis_id=analysis.id,
            user_id=analysis.user_id,
            category=r.category,
            priority=r.priority,
            title=r.title[:200],
            detail=r.detail,
            related_skill=r.related_skill[:120] if r.related_skill else None,
        )
        for r in recommendations
    ]
    await repo.replace_results(analysis, matches, gap_rows, rec_rows)
    analysis.overall_score = Decimal(str(score.overall)).quantize(Decimal("0.01"))
    analysis.confidence = score.confidence
    analysis.summary = narrative.summary
    analysis.degraded_steps = degraded_steps
    analysis.score_breakdown = {
        "components": [c.model_dump(mode="json") for c in score.components],
        "weights": DEFAULT_WEIGHTS.as_dict(),
        "scoring_version": score.scoring_version,
        "taxonomy_version": get_taxonomy().version,
        "confidence_reasons": score.confidence_reasons,
        "ats_checks": ats,
        "narrative": {
            **narrative.model_dump(mode="json"),
            "source": narrative_source,
            "model": narrative_model if narrative_source == "llm" else None,
            "prompt_version": NARRATIVE_VERSION if narrative_source == "llm" else None,
        },
        "evidence_dropped": evidence_dropped,
        "disclaimer": (
            "An estimate of keyword and evidence alignment between this resume and this job "
            "description - not a hiring decision."
        ),
    }
    analysis.status = AnalysisStatus.COMPLETED
    analysis.completed_at = utcnow()
    analysis.progress_step = "completed"
    analysis.error_code = None
    analysis.error_message_safe = None
