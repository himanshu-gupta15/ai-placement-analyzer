"""Deterministic scoring: components -> weighted, re-normalized overall score.

No LLM output is an input here. Same inputs + same SCORING_VERSION -> the same
score, to the cent. Full methodology: docs/SCORING.md.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.ai.analysis.types import ComponentResult, ScoreResult, SkillResult
from app.models.enums import Confidence, MatchStatus, RequirementType


@dataclass(frozen=True, slots=True)
class ScoringWeights:
    required_skills: float = 40
    preferred_skills: float = 10
    experience: float = 20
    projects: float = 15
    education: float = 10
    ats: float = 5

    def as_dict(self) -> dict[str, float]:
        return {
            "required_skills": self.required_skills,
            "preferred_skills": self.preferred_skills,
            "experience": self.experience,
            "projects": self.projects,
            "education": self.education,
            "ats": self.ats,
        }


DEFAULT_WEIGHTS = ScoringWeights()
PARTIAL_CREDIT = 0.5


def skill_component(
    key: str, label: str, skills: Sequence[SkillResult], requirement_type: RequirementType
) -> ComponentResult:
    """(matched + 0.5 * partial) / evaluable; unverifiable items are excluded."""
    relevant = [s for s in skills if s.requirement_type is requirement_type]
    evaluable = [s for s in relevant if s.status is not MatchStatus.UNVERIFIABLE]
    counts = {status.value: 0 for status in MatchStatus}
    for s in relevant:
        counts[s.status.value] += 1
    if not evaluable:
        note = (
            "The job description lists no checkable skills of this kind."
            if not relevant
            else "Only unverifiable requirements of this kind (excluded)."
        )
        return ComponentResult(
            key=key, label=label, weight=0, evaluable=False, score=None, details=counts, note=note
        )
    credit = counts["matched"] + PARTIAL_CREDIT * counts["partial"]
    return ComponentResult(
        key=key,
        label=label,
        weight=0,
        evaluable=True,
        score=round(credit / len(evaluable), 4),
        details={**counts, "evaluable": len(evaluable)},
    )


def combine(
    components: Sequence[ComponentResult],
    *,
    weights: ScoringWeights,
    version: str,
    degraded_steps: Sequence[str],
    extraction_dropped_share: float,
) -> ScoreResult:
    """Weighted mean over evaluable components (weights re-normalized to 100)."""
    table = weights.as_dict()
    results = [c.model_copy(update={"weight": table[c.key]}) for c in components]
    active = sum(c.weight for c in results if c.evaluable)
    total = 0.0
    for c in results:
        c.effective_weight = round(100 * c.weight / active, 4) if c.evaluable and active else 0.0
        if c.evaluable and c.score is not None:
            total += c.effective_weight * c.score
    overall = round(total, 2) if active else 0.0
    confidence, reasons = _confidence(results, degraded_steps, extraction_dropped_share)
    return ScoreResult(
        overall=overall,
        confidence=confidence,
        confidence_reasons=reasons,
        components=results,
        scoring_version=version,
    )


def _confidence(
    components: Sequence[ComponentResult],
    degraded_steps: Sequence[str],
    extraction_dropped_share: float,
) -> tuple[Confidence, list[str]]:
    reasons: list[str] = []
    penalty = 0
    required = next((c for c in components if c.key == "required_skills"), None)
    if required is None or not required.evaluable:
        penalty += 2
        reasons.append("No checkable required skills in the job description.")
    else:
        details = required.details
        evaluable = int(details.get("evaluable", 0))
        if evaluable < 3:
            penalty += 1
            reasons.append("Few checkable required skills.")
        unverifiable = int(details.get("unverifiable", 0))
        if unverifiable and unverifiable >= evaluable:
            penalty += 1
            reasons.append("Many requirements can't be verified from a resume.")
    skipped = [c.label for c in components if not c.evaluable]
    if len(skipped) >= 3:
        penalty += 1
        reasons.append("Several score components couldn't be evaluated.")
    if degraded_steps:
        penalty += 1
        reasons.append("Some optional steps were unavailable: " + ", ".join(degraded_steps) + ".")
    if extraction_dropped_share > 0.25:
        penalty += 1
        reasons.append("Part of the resume extraction couldn't be verified against the text.")
    if penalty == 0:
        return Confidence.HIGH, ["All score components had enough information."]
    return (Confidence.MEDIUM if penalty == 1 else Confidence.LOW), reasons
