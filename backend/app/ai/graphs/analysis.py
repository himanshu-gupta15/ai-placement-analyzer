"""LangGraph workflow for one resume-vs-job analysis.

```
START → validate_input → ensure_embeddings → retrieve_context → match_skills
      → verify_evidence → assess_profile → analyze_gaps → score
      → generate_explanations ⇄ validate_output → (template_explanations) → save_analysis → END
```

* **Required** nodes (validate, match, verify, assess, gaps, score, save) raise on
  failure; the runner turns that into a retry (transient) or a failed analysis.
* **Optional** nodes (embeddings, retrieval, explanations) never fail the run:
  they add to `degraded_steps`, and the analysis completes without them.
* State is checkpointed after every node (thread = analysis id), so a retry
  resumes after the last completed node instead of starting over.
* The user id, the claim and all document access come from `config`, which the
  runner builds from the database row; nothing in state or model output can
  redirect a query to another user's data.
* Document text is loaded per run from the database (and cached in memory for
  the run); it is not copied into checkpoints.
"""

from __future__ import annotations

import operator
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.analysis.evidence import ResumeEvidence, SectionSpan
from app.ai.analysis.gaps import find_gaps, recommendations
from app.ai.analysis.matching import SKILL_CATEGORIES, SkillMatcher
from app.ai.analysis.narrative import (
    MAX_NARRATIVE_ATTEMPTS,
    AnalysisNarrative,
    NarrativeError,
    NarrativeGenerator,
    build_facts,
    template_narrative,
    validate_narrative,
)
from app.ai.analysis.profile import (
    AtsCheck,
    assess_ats,
    assess_education,
    assess_experience,
    assess_projects,
    ats_checks,
)
from app.ai.analysis.types import (
    ComponentResult,
    EvidenceItem,
    GapResult,
    RecommendationResult,
    RequirementInput,
    ScoreResult,
    SkillResult,
)
from app.ai.embeddings import EmbeddingError
from app.ai.rag.retrieval import EvidenceQuery, Retriever
from app.ai.scoring import SCORING_VERSION
from app.ai.scoring.engine import DEFAULT_WEIGHTS, combine, skill_component
from app.ai.skills.taxonomy import Taxonomy, get_taxonomy
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.logging import get_logger
from app.db.session import session_scope
from app.models import Analysis, JobDescription, ResumeVersion
from app.models.enums import (
    DocumentType,
    EmbeddingStatus,
    ExperienceLevel,
    MatchStatus,
    ProcessingStatus,
    RequirementType,
)
from app.repositories.analyses import AnalysisClaim, AnalysisRepository
from app.repositories.chunks import ChunkScope
from app.repositories.indexing import IndexingRepository
from app.repositories.jobs import JobRepository
from app.repositories.resumes import ResumeRepository
from app.services.indexing import DocumentIndexer, page_spans

logger = get_logger(__name__)


class AnalysisInputError(Exception):
    """The inputs can't be analyzed (permanent; not retried)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ClaimLostError(Exception):
    """The analysis was deleted, or another worker took it over."""


class AnalysisState(TypedDict, total=False):
    retrieved: dict[str, list[dict[str, Any]]]
    skills: list[dict[str, Any]]
    components: list[dict[str, Any]]
    ats: list[dict[str, Any]]
    gaps: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
    score: dict[str, Any]
    narrative_raw: dict[str, Any] | None
    narrative: dict[str, Any] | None
    narrative_source: str
    narrative_attempts: int
    narrative_feedback: str | None
    narrative_dropped_quotes: int
    evidence_dropped: int
    degraded_steps: Annotated[list[str], operator.add]


@dataclass(slots=True)
class LoadedInputs:
    text: str
    evidence: ResumeEvidence
    parsed: dict[str, Any]
    metadata: dict[str, Any]
    page_count: int | None
    job_title: str | None
    job_level: ExperienceLevel | None
    requirements: list[RequirementInput]
    today: date
    resume_indexed: bool


def _claim(config: RunnableConfig) -> AnalysisClaim:
    claim = (config.get("configurable") or {}).get("claim")
    if not isinstance(claim, AnalysisClaim):
        raise RuntimeError("analysis graph run without a claim")
    return claim


def _skills(state: AnalysisState) -> list[SkillResult]:
    return [SkillResult.model_validate(s) for s in state.get("skills", [])]


class AnalysisWorkflow:
    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        retriever: Retriever,
        indexer: DocumentIndexer | None,
        narrator: NarrativeGenerator | None,
        taxonomy: Taxonomy | None = None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._settings = settings
        self._retriever = retriever
        self._indexer = indexer
        self._narrator = narrator
        self._taxonomy = taxonomy or get_taxonomy()
        self._inputs: dict[uuid.UUID, LoadedInputs] = {}

    @property
    def narrator(self) -> NarrativeGenerator | None:
        return self._narrator

    def forget(self, analysis_id: uuid.UUID) -> None:
        self._inputs.pop(analysis_id, None)

    # ------------------------------------------------------------------ graph

    def build(self, checkpointer: BaseCheckpointSaver[Any] | None) -> CompiledStateGraph[Any]:
        graph = StateGraph(AnalysisState)
        graph.add_node("validate_input", self.validate_input)
        graph.add_node("ensure_embeddings", self.ensure_embeddings)
        graph.add_node("retrieve_context", self.retrieve_context)
        graph.add_node("match_skills", self.match_skills)
        graph.add_node("verify_evidence", self.verify_evidence)
        graph.add_node("assess_profile", self.assess_profile)
        graph.add_node("analyze_gaps", self.analyze_gaps)
        graph.add_node("score", self.score)
        graph.add_node("generate_explanations", self.generate_explanations)
        graph.add_node("validate_output", self.validate_output)
        graph.add_node("template_explanations", self.template_explanations)
        graph.add_node("save_analysis", self.save_analysis)

        graph.add_edge(START, "validate_input")
        graph.add_edge("validate_input", "ensure_embeddings")
        graph.add_edge("ensure_embeddings", "retrieve_context")
        graph.add_edge("retrieve_context", "match_skills")
        graph.add_edge("match_skills", "verify_evidence")
        graph.add_edge("verify_evidence", "assess_profile")
        graph.add_edge("assess_profile", "analyze_gaps")
        graph.add_edge("analyze_gaps", "score")
        graph.add_edge("score", "generate_explanations")
        graph.add_conditional_edges(
            "generate_explanations",
            self._after_generate,
            {"validate": "validate_output", "template": "template_explanations"},
        )
        graph.add_conditional_edges(
            "validate_output",
            self._after_validate,
            {
                "retry": "generate_explanations",
                "template": "template_explanations",
                "save": "save_analysis",
            },
        )
        graph.add_edge("template_explanations", "save_analysis")
        graph.add_edge("save_analysis", END)
        return graph.compile(checkpointer=checkpointer)

    # ------------------------------------------------------------------ helpers

    async def _progress(self, config: RunnableConfig, step: str) -> None:
        claim = _claim(config)
        try:
            async with session_scope(self._sessionmaker) as session:
                await AnalysisRepository(session).set_progress(claim, step)
        except Exception as exc:  # progress is informational only
            logger.warning("analysis_progress_failed", error_type=type(exc).__name__)

    async def _load(self, claim: AnalysisClaim) -> LoadedInputs:
        cached = self._inputs.get(claim.id)
        if cached is not None:
            return cached
        async with session_scope(self._sessionmaker) as session:
            analysis = await AnalysisRepository(session).get(claim.user_id, claim.id)
            if analysis is None:
                raise ClaimLostError()
            resumes = ResumeRepository(session)
            version = await resumes.get_version_by_id(claim.user_id, claim.resume_version_id)
            job = await JobRepository(session).get(claim.user_id, claim.job_description_id)
            self._check_inputs(analysis, version, job)
            assert version is not None and job is not None
            sections = [
                SectionSpan(s.section_type, s.char_start, s.char_end)
                for s in await resumes.sections(claim.user_id, version.id)
                if s.char_start is not None and s.char_end is not None
            ]
            requirements = [
                RequirementInput(
                    id=str(r.id),
                    category=r.category.value,
                    text=r.text,
                    normalized_skill=r.normalized_skill,
                    min_years=r.min_years,
                    order_index=r.order_index,
                )
                for r in await JobRepository(session).requirements(claim.user_id, job.id)
            ]
            if not requirements:
                raise AnalysisInputError(
                    "ANALYSIS_NO_REQUIREMENTS",
                    "The job description has no requirements to compare against.",
                )
            text = version.normalized_text or ""
            embeddings = self._retriever.embeddings
            loaded = LoadedInputs(
                text=text,
                evidence=ResumeEvidence(
                    text, sections, page_spans(version.pages, len(text)), self._taxonomy
                ),
                parsed=dict(version.parsed or {}),
                metadata=dict(version.extraction_metadata or {}),
                page_count=version.page_count,
                job_title=job.title,
                job_level=(
                    job.experience_level
                    if job.experience_level is not ExperienceLevel.UNSPECIFIED
                    else job.seniority_inferred
                ),
                requirements=requirements,
                today=analysis.created_at.date(),
                resume_indexed=(
                    version.embedding_status is EmbeddingStatus.COMPLETED
                    and version.embedding_model == embeddings.get_model_name()
                    and version.embedding_dim == embeddings.get_dimensions()
                    and version.embedding_text_sha256 == version.normalized_text_sha256
                ),
            )
        self._inputs[claim.id] = loaded
        return loaded

    @staticmethod
    def _check_inputs(
        analysis: Analysis, version: ResumeVersion | None, job: JobDescription | None
    ) -> None:
        if version is None or job is None:
            raise AnalysisInputError(
                "ANALYSIS_INPUT_MISSING", "The resume version or job description no longer exists."
            )
        if version.status is not ProcessingStatus.COMPLETED or not version.normalized_text:
            raise AnalysisInputError(
                "DOCUMENT_NOT_READY", "The resume has not finished processing."
            )
        if job.status is not ProcessingStatus.COMPLETED:
            raise AnalysisInputError(
                "DOCUMENT_NOT_READY", "The job description has not finished processing."
            )
        if version.normalized_text_sha256 != analysis.resume_text_sha256:
            raise AnalysisInputError(
                "ANALYSIS_INPUT_CHANGED",
                "The resume text changed after the analysis was requested.",
            )
        if job.requirements_revision != analysis.jd_requirements_revision:
            raise AnalysisInputError(
                "ANALYSIS_INPUT_CHANGED",
                "The job requirements were edited after the analysis was requested. Run it again.",
            )

    # ------------------------------------------------------------------ nodes

    async def validate_input(self, state: AnalysisState, config: RunnableConfig) -> dict[str, Any]:
        await self._progress(config, "validating")
        await self._load(_claim(config))
        return {}

    async def ensure_embeddings(
        self, state: AnalysisState, config: RunnableConfig
    ) -> dict[str, Any]:
        """Optional: make sure the resume is indexed with the current model."""
        claim = _claim(config)
        inputs = await self._load(claim)
        if inputs.resume_indexed:
            return {}
        await self._progress(config, "indexing_resume")
        if self._indexer is None:
            return {"degraded_steps": ["retrieval"]}
        try:
            embeddings = self._retriever.embeddings
            async with session_scope(self._sessionmaker) as session:
                await IndexingRepository(session, DocumentType.RESUME).mark_pending(
                    claim.resume_version_id,
                    now=utcnow(),
                    model=embeddings.get_model_name(),
                    dim=embeddings.get_dimensions(),
                    user_id=claim.user_id,
                )
            outcome = await self._indexer.index(DocumentType.RESUME, claim.resume_version_id)
        except Exception as exc:
            logger.warning("analysis_indexing_unavailable", error_type=type(exc).__name__)
            return {"degraded_steps": ["retrieval"]}
        if outcome != "completed":
            return {"degraded_steps": ["retrieval"]}
        inputs.resume_indexed = True
        return {}

    async def retrieve_context(
        self, state: AnalysisState, config: RunnableConfig
    ) -> dict[str, Any]:
        """Optional: semantic evidence per skill requirement from the resume's chunks."""
        if "retrieval" in state.get("degraded_steps", []):
            return {"retrieved": {}}
        claim = _claim(config)
        inputs = await self._load(claim)
        await self._progress(config, "retrieving_evidence")
        queries = [
            EvidenceQuery(
                key=r.id,
                text=r.text,
                terms=(r.normalized_skill,) if r.normalized_skill else (),
            )
            for r in inputs.requirements
            if SKILL_CATEGORIES.get(r.category)
            in (RequirementType.REQUIRED, RequirementType.PREFERRED)
        ]
        try:
            async with session_scope(self._sessionmaker) as session:
                results, degraded = await self._retriever.retrieve_many(
                    session,
                    user_id=claim.user_id,
                    queries=queries,
                    scope=ChunkScope(
                        document_type=DocumentType.RESUME,
                        resume_version_ids=(claim.resume_version_id,),
                    ),
                    top_k=3,
                )
        except (EmbeddingError, OSError, TimeoutError) as exc:
            logger.warning("analysis_retrieval_unavailable", error_type=type(exc).__name__)
            return {"retrieved": {}, "degraded_steps": ["retrieval"]}
        retrieved = {
            key: [
                {
                    "content": c.content,
                    "section_type": c.source.section_type.value if c.source.section_type else None,
                    "char_start": c.source.char_start,
                    "char_end": c.source.char_end,
                    "page_start": c.source.page_start,
                    "similarity": c.similarity,
                    "methods": c.methods,
                }
                for c in result.chunks
            ]
            for key, result in results.items()
        }
        update: dict[str, Any] = {"retrieved": retrieved}
        if degraded:
            update["degraded_steps"] = ["retrieval"]
        return update

    async def match_skills(self, state: AnalysisState, config: RunnableConfig) -> dict[str, Any]:
        inputs = await self._load(_claim(config))
        await self._progress(config, "matching_skills")
        matcher = SkillMatcher(
            inputs.evidence,
            self._taxonomy,
            min_similarity=max(
                self._settings.retrieval_min_similarity,
                self._settings.analysis_semantic_min_similarity,
            ),
        )
        results = matcher.match_all(inputs.requirements, state.get("retrieved") or {})
        return {"skills": [r.model_dump(mode="json") for r in results]}

    async def verify_evidence(self, state: AnalysisState, config: RunnableConfig) -> dict[str, Any]:
        """Every evidence quote must be exactly the resume text at its offsets."""
        inputs = await self._load(_claim(config))
        dropped = 0
        verified: list[SkillResult] = []
        for skill in _skills(state):
            kept: list[EvidenceItem] = []
            for item in skill.evidence:
                if inputs.text[item.char_start : item.char_end] == item.quote:
                    kept.append(item)
                else:
                    dropped += 1
            if skill.status is MatchStatus.MATCHED and not any(
                e.strength == "demonstrated" for e in kept
            ):
                skill = skill.model_copy(
                    update={"status": MatchStatus.PARTIAL, "reason": skill.reason + " (unverified)"}
                )
            verified.append(skill.model_copy(update={"evidence": kept}))
        if dropped:
            logger.warning("analysis_evidence_dropped", count=dropped)
        return {
            "skills": [s.model_dump(mode="json") for s in verified],
            "evidence_dropped": dropped,
        }

    async def assess_profile(self, state: AnalysisState, config: RunnableConfig) -> dict[str, Any]:
        inputs = await self._load(_claim(config))
        await self._progress(config, "assessing_profile")
        skills = _skills(state)
        checks = ats_checks(inputs.text, inputs.evidence, inputs.page_count, inputs.metadata)
        components = [
            assess_experience(
                inputs.parsed, inputs.requirements, inputs.job_level, skills, inputs.today
            ),
            assess_projects(inputs.parsed, skills),
            assess_education(inputs.parsed, inputs.requirements),
            assess_ats(checks),
        ]
        return {
            "components": [c.model_dump(mode="json") for c in components],
            "ats": [{"key": c.key, "passed": c.passed, "tip": c.tip} for c in checks],
        }

    async def analyze_gaps(self, state: AnalysisState, config: RunnableConfig) -> dict[str, Any]:
        skills = _skills(state)
        gaps = find_gaps(skills)
        components = [ComponentResult.model_validate(c) for c in state.get("components", [])]
        checks = [AtsCheck(c["key"], c["passed"], c["tip"]) for c in state.get("ats", [])]
        recs = recommendations(gaps, components, checks)
        return {
            "gaps": [g.model_dump(mode="json") for g in gaps],
            "recommendations": [r.model_dump(mode="json") for r in recs],
        }

    async def score(self, state: AnalysisState, config: RunnableConfig) -> dict[str, Any]:
        inputs = await self._load(_claim(config))
        await self._progress(config, "scoring")
        skills = _skills(state)
        components = [
            skill_component("required_skills", "Required skills", skills, RequirementType.REQUIRED),
            skill_component(
                "preferred_skills", "Preferred skills", skills, RequirementType.PREFERRED
            ),
            *(ComponentResult.model_validate(c) for c in state.get("components", [])),
        ]
        verification = (inputs.metadata.get("ai") or {}).get("verification") or {}
        kept = int(verification.get("kept") or 0)
        dropped = int(verification.get("dropped_total") or 0)
        result = combine(
            components,
            weights=DEFAULT_WEIGHTS,
            version=SCORING_VERSION,
            degraded_steps=sorted(set(state.get("degraded_steps", []))),
            extraction_dropped_share=dropped / (kept + dropped) if kept + dropped else 0.0,
        )
        return {"score": result.model_dump(mode="json")}

    async def generate_explanations(
        self, state: AnalysisState, config: RunnableConfig
    ) -> dict[str, Any]:
        """Optional LLM step; it only explains, its output never changes the score."""
        attempts = state.get("narrative_attempts", 0) + 1
        if self._narrator is None:
            return {"narrative_raw": None, "narrative_attempts": attempts}
        inputs = await self._load(_claim(config))
        await self._progress(config, "writing_explanations")
        skills = _skills(state)
        gaps = [GapResult.model_validate(g) for g in state.get("gaps", [])]
        score = ScoreResult.model_validate(state["score"])
        try:
            narrative = await self._narrator.generate(
                inputs.job_title or "", build_facts(skills, gaps, score),
                state.get("narrative_feedback"),
            )  # fmt: skip
        except NarrativeError as exc:
            logger.warning("analysis_narrative_failed", kind=exc.kind, detail=exc.detail)
            if exc.kind == "invalid_output" and attempts < MAX_NARRATIVE_ATTEMPTS:
                return {
                    "narrative_raw": None,
                    "narrative_attempts": attempts,
                    "narrative_feedback": "it did not match the required output schema.",
                }
            return {"narrative_raw": None, "narrative_attempts": MAX_NARRATIVE_ATTEMPTS}
        return {"narrative_raw": narrative.model_dump(mode="json"), "narrative_attempts": attempts}

    def _after_generate(self, state: AnalysisState) -> Literal["validate", "template"]:
        if state.get("narrative_raw") is not None:
            return "validate"
        if (
            self._narrator is not None
            and state.get("narrative_attempts", 0) < MAX_NARRATIVE_ATTEMPTS
        ):
            return "validate"  # validate_output routes the retry
        return "template"

    async def validate_output(self, state: AnalysisState, config: RunnableConfig) -> dict[str, Any]:
        raw = state.get("narrative_raw")
        if raw is None:
            return {"narrative": None}
        inputs = await self._load(_claim(config))
        skills = _skills(state)
        gaps = [GapResult.model_validate(g) for g in state.get("gaps", [])]
        checked = validate_narrative(
            AnalysisNarrative.model_validate(raw), inputs.evidence, skills, gaps
        )
        if checked.problems:
            logger.warning("analysis_narrative_rejected", problems=checked.problems)
            return {
                "narrative": None,
                "narrative_feedback": "; ".join(checked.problems) + ".",
            }
        return {
            "narrative": checked.narrative.model_dump(mode="json"),
            "narrative_source": "llm",
            "narrative_dropped_quotes": checked.dropped_strengths,
        }

    def _after_validate(self, state: AnalysisState) -> Literal["retry", "template", "save"]:
        if state.get("narrative") is not None:
            return "save"
        if state.get("narrative_attempts", 0) < MAX_NARRATIVE_ATTEMPTS:
            return "retry"
        return "template"

    async def template_explanations(
        self, state: AnalysisState, config: RunnableConfig
    ) -> dict[str, Any]:
        inputs = await self._load(_claim(config))
        narrative = template_narrative(
            _skills(state), [GapResult.model_validate(g) for g in state.get("gaps", [])],
            inputs.job_title,
        )  # fmt: skip
        update: dict[str, Any] = {
            "narrative": narrative.model_dump(mode="json"),
            "narrative_source": "template",
        }
        if self._narrator is not None:
            update["degraded_steps"] = ["explanations"]
        return update

    async def save_analysis(self, state: AnalysisState, config: RunnableConfig) -> dict[str, Any]:
        from app.services.analysis_results import persist_results

        claim = _claim(config)
        await self._progress(config, "saving")
        async with session_scope(self._sessionmaker) as session:
            repo = AnalysisRepository(session)
            analysis = await repo.load_owned(claim)
            if analysis is None:
                raise ClaimLostError()
            await persist_results(
                repo,
                analysis,
                skills=_skills(state),
                gaps=[GapResult.model_validate(g) for g in state.get("gaps", [])],
                recommendations=[
                    RecommendationResult.model_validate(r) for r in state.get("recommendations", [])
                ],
                score=ScoreResult.model_validate(state["score"]),
                narrative=AnalysisNarrative.model_validate(state["narrative"]),
                narrative_source=state.get("narrative_source", "template"),
                narrative_model=self._narrator.model_name if self._narrator else None,
                ats=state.get("ats", []),
                degraded_steps=sorted(set(state.get("degraded_steps", []))),
                evidence_dropped=state.get("evidence_dropped", 0)
                + state.get("narrative_dropped_quotes", 0),
            )
        return {}
