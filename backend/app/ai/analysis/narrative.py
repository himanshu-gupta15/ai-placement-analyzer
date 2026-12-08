"""Analysis narrative: LLM explanation with validation, or a deterministic template.

The narrative never affects the score. Output is validated before use:

* the summary may not state scores/percentages or hiring predictions;
* every strength must quote resume text that really exists (else it is dropped);
* improvements may only name skills that are actually gaps or partial matches.

An invalid answer is retried with feedback (`MAX_NARRATIVE_ATTEMPTS`), then the
template narrative is used and the step is reported as degraded.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field, ValidationError

from app.ai.analysis.evidence import ResumeEvidence
from app.ai.analysis.types import GapResult, ScoreResult, SkillResult
from app.ai.extraction import classify_provider_error
from app.ai.prompts.analysis import (
    ANALYSIS_NARRATIVE_PROMPT_VERSION,
    NARRATIVE_PROMPT,
    wrap_analysis,
)
from app.core.config import LLMProvider, Settings
from app.core.logging import get_logger
from app.models.enums import MatchStatus

logger = get_logger(__name__)

MAX_NARRATIVE_ATTEMPTS = 2


class StrengthPoint(BaseModel):
    point: str = Field(max_length=300)
    evidence_quote: str = Field(max_length=400, description="A verbatim evidence quote")


class ImprovementPoint(BaseModel):
    point: str = Field(max_length=300)
    related_skill: str | None = Field(default=None, max_length=120)


class AnalysisNarrative(BaseModel):
    """Plain-language explanation of an already computed analysis."""

    summary: str = Field(max_length=900)
    strengths: list[StrengthPoint] = Field(default_factory=list, max_length=6)
    improvements: list[ImprovementPoint] = Field(default_factory=list, max_length=6)


NarrativeSource = Literal["llm", "template"]


class NarrativeError(Exception):
    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind  # transient | permanent | invalid_output
        self.detail = detail


class NarrativeGenerator(Protocol):
    @property
    def model_name(self) -> str: ...

    async def generate(
        self, job_title: str, facts: str, feedback: str | None
    ) -> AnalysisNarrative: ...


class LangChainNarrativeGenerator:
    def __init__(self, model: BaseChatModel, *, model_name: str, timeout_s: float) -> None:
        self._model = model
        self._model_name = model_name
        self._timeout_s = timeout_s

    @property
    def model_name(self) -> str:
        return self._model_name

    async def generate(self, job_title: str, facts: str, feedback: str | None) -> AnalysisNarrative:
        chain = NARRATIVE_PROMPT | self._model.with_structured_output(
            AnalysisNarrative, method="function_calling"
        )
        extra = (
            f"\n\nYour previous answer was rejected: {feedback} Answer again, following all rules."
            if feedback
            else ""
        )
        try:
            result = await asyncio.wait_for(
                chain.ainvoke(
                    {"job_title": job_title or "(untitled)", "analysis": wrap_analysis(facts),
                     "feedback": extra}
                ),
                timeout=self._timeout_s,
            )  # fmt: skip
        except Exception as exc:
            raise NarrativeError(classify_provider_error(exc), type(exc).__name__) from exc
        if isinstance(result, dict):
            try:
                return AnalysisNarrative.model_validate(result)
            except ValidationError as exc:
                raise NarrativeError("invalid_output", "ValidationError") from exc
        if not isinstance(result, AnalysisNarrative):
            raise NarrativeError("invalid_output", type(result).__name__)
        return result


def create_narrative_generator(settings: Settings) -> NarrativeGenerator | None:
    """None with the offline provider: the deterministic template is used."""
    if settings.llm_provider is LLMProvider.FAKE:
        return None
    from app.ai.providers import create_chat_model

    return LangChainNarrativeGenerator(
        create_chat_model(settings),
        model_name=settings.llm_model,
        timeout_s=settings.llm_timeout_s * (settings.llm_max_retries + 1) + 10,
    )


# ----------------------------------------------------------------------------- facts


def build_facts(
    skills: Sequence[SkillResult], gaps: Sequence[GapResult], score: ScoreResult
) -> str:
    """Compact JSON of the deterministic results (no score numbers are included)."""
    return json.dumps(
        {
            "skills": [
                {
                    "skill": s.skill,
                    "type": s.requirement_type.value,
                    "status": s.status.value,
                    "why": s.reason,
                    "evidence": [{"quote": e.quote, "section": e.section_type} for e in s.evidence],
                }
                for s in skills
            ],
            "gaps": [{"skill": g.skill, "type": g.gap_type.value} for g in gaps],
            "components": [
                {"name": c.label, "assessed": c.evaluable, "note": c.note} for c in score.components
            ],
            "confidence": score.confidence.value,
        },
        ensure_ascii=False,
    )


# ----------------------------------------------------------------------------- validation

_SCORE_CLAIM = re.compile(
    r"\b\d{1,3}(?:\.\d+)?\s*(?:%|percent\b|/\s*100\b|out of 100\b|points?\b)|"
    r"\b(?:score|scored|rating|rated)\b|"
    r"\b(?:will|would|guaranteed to)\s+(?:get|be)\s+(?:hired|selected|shortlisted)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ValidatedNarrative:
    narrative: AnalysisNarrative
    dropped_strengths: int = 0
    problems: list[str] = field(default_factory=list)


def validate_narrative(
    narrative: AnalysisNarrative,
    evidence: ResumeEvidence,
    skills: Sequence[SkillResult],
    gaps: Sequence[GapResult],
) -> ValidatedNarrative:
    problems: list[str] = []
    texts = [narrative.summary, *(s.point for s in narrative.strengths)]
    texts += [i.point for i in narrative.improvements]
    if any(_SCORE_CLAIM.search(t) for t in texts):
        problems.append("it states a score, percentage or hiring prediction")
    if not narrative.summary.strip():
        problems.append("the summary is empty")
    kept = [s for s in narrative.strengths if evidence.verify(s.evidence_quote)]
    dropped = len(narrative.strengths) - len(kept)
    allowed = {g.skill.casefold() for g in gaps} | {
        s.skill.casefold() for s in skills if s.status is not MatchStatus.MATCHED
    }
    improvements = [
        i
        if i.related_skill is None or i.related_skill.casefold() in allowed
        else i.model_copy(update={"related_skill": None})
        for i in narrative.improvements
    ]
    if narrative.strengths and not kept:
        problems.append("none of the strengths quote the resume exactly")
    cleaned = narrative.model_copy(update={"strengths": kept, "improvements": improvements})
    return ValidatedNarrative(cleaned, dropped, problems)


# ----------------------------------------------------------------------------- template


def template_narrative(
    skills: Sequence[SkillResult], gaps: Sequence[GapResult], job_title: str | None
) -> AnalysisNarrative:
    required = [s for s in skills if s.requirement_type.value == "required"]
    checkable = [s for s in required if s.status is not MatchStatus.UNVERIFIABLE]
    matched = [s for s in checkable if s.status is MatchStatus.MATCHED]
    partial = [s for s in checkable if s.status is MatchStatus.PARTIAL]
    role = f" for {job_title}" if job_title else ""
    if checkable:
        summary = (
            f"Your resume shows {len(matched)} of the {len(checkable)} checkable required "
            f"skills{role} with evidence"
            + (f", and {len(partial)} more partially" if partial else "")
            + "."
        )
    else:
        summary = f"The job description{role} lists no required skills that can be checked."
    missing = [g for g in gaps if g.gap_type.value == "missing_required"]
    if missing:
        summary += " The main gaps are " + ", ".join(g.skill for g in missing[:3]) + "."
    strengths = [
        StrengthPoint(point=f"{s.skill}: {s.reason}", evidence_quote=s.evidence[0].quote)
        for s in matched[:4]
        if s.evidence
    ]
    improvements = [
        ImprovementPoint(point=g.why_it_matters, related_skill=g.skill) for g in gaps[:4]
    ]
    return AnalysisNarrative(summary=summary, strengths=strengths, improvements=improvements)


NARRATIVE_VERSION = ANALYSIS_NARRATIVE_PROMPT_VERSION
