"""Interview preparation: question library and mock interview sessions.

Session state machine (one row per asked question in interview_responses):

    pending --answer--> evaluated | evaluation_failed --retry--> evaluated
    pending --skip / finish--> skipped

* Only the current (pending) question can be answered; the session row is locked
  while answering, so concurrent submissions can't both succeed.
* An answer is stored before it is evaluated: if the LLM is unavailable the answer is
  kept (evaluation_failed) and can be evaluated again later. A question that was not
  answered is never scored (also enforced by a database CHECK).
* After an evaluated answer, the interviewer may ask one follow-up (within the
  session's follow-up budget); then the next planned question is asked.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import mean
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.interview.categories import CATEGORIES
from app.ai.interview.evaluation import AnswerEvaluator
from app.ai.interview.generation import QuestionGenerator
from app.ai.interview.types import (
    CRITERIA,
    InterviewContext,
    QuestionForEvaluation,
    question_hash,
)
from app.ai.structured import LLMCallError
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import AppError, ConflictError, ErrorCode, NotFoundError
from app.core.logging import get_logger
from app.core.rate_limit import RateLimiter, RateLimitPolicy
from app.models import InterviewQuestion, InterviewResponse, InterviewSession
from app.models.enums import (
    Difficulty,
    GenerationSource,
    InterviewMode,
    QuestionCategory,
    ResponseKind,
    ResponseStatus,
    SessionStatus,
)
from app.repositories.interviews import InterviewRepository, QuestionFilters
from app.services.insights import InsightService

logger = get_logger(__name__)

DISCLAIMER = (
    "AI practice feedback is an estimate to help you prepare. It is not an objective measure "
    "of your ability and not a hiring decision."
)
_DEFAULT_PERSONAL = (QuestionCategory.PROJECT, QuestionCategory.BEHAVIORAL, QuestionCategory.HR)


def _policy(name: str, per_hour: int) -> RateLimitPolicy:
    return RateLimitPolicy(name, limit=per_hour, window_s=60 * 60)


class AnswerTooLongError(AppError):
    status_code = 422
    code = ErrorCode.VALIDATION_ERROR


def relevant_categories(context: InterviewContext, limit: int = 6) -> list[QuestionCategory]:
    """Categories that fit the job and resume: technologies involved first, then core topics."""
    scored: list[tuple[int, QuestionCategory]] = []
    for category, info in CATEGORIES.items():
        if info.personal:
            continue
        statuses = [context.skill_status[k] for k in info.skills if k in context.skill_status]
        if statuses:
            # missing first (to prepare), then partial, then matched (depth questions)
            rank = min({"missing": 0, "partial": 1, "matched": 2}[s] for s in statuses)
            scored.append((rank, category))
    chosen = [c for _, c in sorted(scored, key=lambda x: x[0])][: max(1, limit - 3)]
    if len(chosen) < limit - 3:
        chosen.append(QuestionCategory.DSA)
    personal = [QuestionCategory.PROJECT] if context.projects or context.experience else []
    return list(
        dict.fromkeys([*chosen, *personal, QuestionCategory.BEHAVIORAL, QuestionCategory.HR])
    )[:limit]


def questions_for_duration(minutes: int) -> int:
    return max(2, min(12, round(minutes / 6)))


@dataclass(slots=True)
class GeneratedBatch:
    questions: list[InterviewQuestion]
    requested: int
    degraded: bool
    sources: dict[str, int]


@dataclass(slots=True)
class SessionDetail:
    session: InterviewSession
    responses: list[InterviewResponse]
    questions: dict[uuid.UUID, InterviewQuestion] = field(default_factory=dict)

    @property
    def current(self) -> InterviewResponse | None:
        return next((r for r in self.responses if r.status is ResponseStatus.PENDING), None)

    @property
    def follow_ups_used(self) -> int:
        return sum(1 for r in self.responses if r.kind is ResponseKind.FOLLOW_UP)

    @property
    def main_asked(self) -> int:
        return sum(1 for r in self.responses if r.kind is ResponseKind.QUESTION)


def summarize(responses: list[InterviewResponse]) -> dict[str, Any]:
    """Deterministic aggregation of evaluated answers (unanswered ones are never scored)."""
    evaluated = [r for r in responses if r.status is ResponseStatus.EVALUATED]
    criteria: dict[str, float | None] = {}
    for criterion in CRITERIA:
        values = [
            r.criterion_scores[criterion]
            for r in evaluated
            if r.criterion_scores.get(criterion) is not None
        ]
        criteria[criterion] = round(mean(values), 1) if values else None
    by_category: dict[str, list[float]] = defaultdict(list)
    for r in evaluated:
        if r.category and r.overall_score is not None:
            by_category[r.category.value].append(r.overall_score)
    missing = Counter(c for r in evaluated for c in r.missing_concepts)
    rated = {k: v for k, v in criteria.items() if v is not None}
    ordered = sorted(rated, key=lambda k: rated[k])
    return {
        "asked": len(responses),
        "evaluated": len(evaluated),
        "skipped": sum(1 for r in responses if r.status is ResponseStatus.SKIPPED),
        "unevaluated": sum(1 for r in responses if r.status is ResponseStatus.EVALUATION_FAILED),
        "follow_ups": sum(1 for r in responses if r.kind is ResponseKind.FOLLOW_UP),
        "overall": (
            round(mean(r.overall_score for r in evaluated if r.overall_score is not None), 1)
            if evaluated
            else None
        ),
        "criteria": criteria,
        "by_category": {k: round(mean(v), 1) for k, v in by_category.items()},
        "strongest": ordered[-2:][::-1] if len(ordered) >= 2 else ordered,
        "focus_areas": ordered[:2],
        "frequently_missed_concepts": [c for c, _ in missing.most_common(5)],
        "evaluation_sources": dict(
            Counter(r.evaluation_source.value for r in evaluated if r.evaluation_source)
        ),
        "disclaimer": DISCLAIMER,
    }


class InterviewService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        limiter: RateLimiter,
        generator: QuestionGenerator,
        evaluator: AnswerEvaluator,
    ) -> None:
        self._session = session
        self._settings = settings
        self._limiter = limiter
        self._generator = generator
        self._evaluator = evaluator
        self._repo = InterviewRepository(session)
        self._insights = InsightService(session)

    # ================================================================== question library

    async def generate_questions(
        self,
        *,
        user_id: uuid.UUID,
        analysis_id: uuid.UUID,
        categories: list[QuestionCategory] | None,
        difficulty: Difficulty | None,
        count: int,
    ) -> GeneratedBatch:
        await self._limiter.enforce(
            _policy("questions_user", self._settings.question_generations_per_hour), str(user_id)
        )
        analysis = await self._insights.completed_analysis(user_id, analysis_id)
        context = await self._insights.interview_context(user_id, analysis)
        chosen = list(dict.fromkeys(categories or relevant_categories(context)))
        questions, degraded, sources = await self._generate_into_bank(
            user_id=user_id,
            analysis_id=analysis.id,
            job_description_id=analysis.job_description_id,
            context=context,
            categories=chosen,
            difficulty=difficulty,
            count=count,
        )
        return GeneratedBatch(questions, count, degraded, sources)

    async def _generate_into_bank(
        self,
        *,
        user_id: uuid.UUID,
        analysis_id: uuid.UUID | None,
        job_description_id: uuid.UUID | None,
        context: InterviewContext,
        categories: list[QuestionCategory],
        difficulty: Difficulty | None,
        count: int,
    ) -> tuple[list[InterviewQuestion], bool, dict[str, int]]:
        existing = await self._repo.existing(user_id, analysis_id)
        outcome = await self._generator.generate(
            context,
            categories,
            difficulty,
            count,
            {h for h, _ in existing},
            [q for _, q in existing][-40:],
        )
        batch = uuid.uuid4()
        rows = [
            {
                "user_id": user_id,
                "analysis_id": analysis_id,
                "job_description_id": job_description_id,
                "category": s.question.category,
                "difficulty": s.question.difficulty,
                "topic": s.question.topic[:120],
                "question": s.question.question,
                "question_hash": question_hash(s.question.question),
                "rationale": s.question.why_asked,
                "key_concepts": s.question.expected_concepts,
                "sample_answer": s.question.sample_answer,
                "follow_up_questions": s.question.follow_up_questions,
                "generation_batch_id": batch,
                "source": s.source,
            }
            for s in outcome.questions
        ]
        ids = await self._repo.insert_questions(rows)
        stored = await self._repo.get_questions(user_id, ids)
        ordered = [stored[i] for i in ids]
        sources = dict(Counter(q.source.value for q in ordered))
        logger.info(
            "questions_generated",
            requested=count,
            created=len(ordered),
            degraded=outcome.degraded,
            sources=sources,
        )
        return ordered, outcome.degraded, sources

    async def list_questions(
        self, *, user_id: uuid.UUID, filters: QuestionFilters, page: int, page_size: int
    ) -> tuple[list[InterviewQuestion], int, dict[str, int]]:
        items, total = await self._repo.list_questions(
            user_id, filters, page=page, page_size=page_size
        )
        return items, total, await self._repo.question_counts(user_id, filters)

    async def update_question(
        self,
        *,
        user_id: uuid.UUID,
        question_id: uuid.UUID,
        is_saved: bool | None,
        is_completed: bool | None,
    ) -> InterviewQuestion:
        question = await self._repo.get_question(user_id, question_id)
        if question is None:
            raise NotFoundError("Question not found.")
        if is_saved is not None:
            question.is_saved = is_saved
        if is_completed is not None:
            question.is_completed = is_completed
        await self._session.flush()
        return question

    async def delete_question(self, *, user_id: uuid.UUID, question_id: uuid.UUID) -> None:
        question = await self._repo.get_question(user_id, question_id)
        if question is None:
            raise NotFoundError("Question not found.")
        await self._repo.delete(question)

    # ================================================================== sessions

    async def create_session(
        self,
        *,
        user_id: uuid.UUID,
        analysis_id: uuid.UUID | None,
        target_role: str | None,
        category: QuestionCategory | None,
        difficulty: Difficulty,
        duration_minutes: int,
    ) -> SessionDetail:
        await self._limiter.enforce(
            _policy("interview_sessions_user", self._settings.interview_sessions_per_hour),
            str(user_id),
        )
        if analysis_id is not None:
            analysis = await self._insights.completed_analysis(user_id, analysis_id)
            context = await self._insights.interview_context(user_id, analysis, target_role)
            job_id: uuid.UUID | None = analysis.job_description_id
        else:
            context = InterviewContext(target_role=(target_role or "Software Engineer")[:200])
            job_id = None
        count = questions_for_duration(duration_minutes)
        categories = [category] if category else relevant_categories(context)
        plan = await self._plan(
            user_id, analysis_id, job_id, context, categories, difficulty, count
        )
        if not plan:
            raise ConflictError(
                "No new questions are available for this selection. Try another category or "
                "difficulty.",
                code=ErrorCode.NO_QUESTIONS_AVAILABLE,
            )
        mode = (
            InterviewMode.MIXED
            if category is None
            else (InterviewMode.HR if CATEGORIES[category].personal else InterviewMode.TECHNICAL)
        )
        session = InterviewSession(
            user_id=user_id,
            analysis_id=analysis_id,
            job_description_id=job_id,
            mode=mode,
            target_role=context.target_role,
            category=category,
            difficulty=difficulty,
            duration_minutes=duration_minutes,
            max_questions=len(plan),
            max_follow_ups=min(3, len(plan) // 2),
            question_plan=[str(q.id) for q in plan],
            current_index=0,
        )
        await self._repo.add(session)
        first = self._ask(session, plan[0], order_index=0)
        await self._repo.add(first)
        return SessionDetail(session, [first], {q.id: q for q in plan})

    async def _plan(
        self,
        user_id: uuid.UUID,
        analysis_id: uuid.UUID | None,
        job_id: uuid.UUID | None,
        context: InterviewContext,
        categories: list[QuestionCategory],
        difficulty: Difficulty,
        count: int,
    ) -> list[InterviewQuestion]:
        """Unpracticed questions from the library first, generating more when needed."""
        existing, _ = await self._repo.list_questions(
            user_id,
            QuestionFilters(
                analysis_id=analysis_id,
                categories=tuple(categories),
                difficulty=difficulty,
                is_completed=False,
            ),
            page=1,
            page_size=100,
        )
        if analysis_id is None:
            existing = [q for q in existing if q.analysis_id is None]
        picked = _spread(existing, categories, count)
        if len(picked) < count:
            new, _, _ = await self._generate_into_bank(
                user_id=user_id,
                analysis_id=analysis_id,
                job_description_id=job_id,
                context=context,
                categories=categories,
                difficulty=difficulty,
                count=count - len(picked),
            )
            picked += new
        return picked[:count]

    @staticmethod
    def _ask(
        session: InterviewSession,
        question: InterviewQuestion,
        *,
        order_index: int,
    ) -> InterviewResponse:
        return InterviewResponse(
            session_id=session.id,
            user_id=session.user_id,
            question_id=question.id,
            question_text=question.question,
            order_index=order_index,
            kind=ResponseKind.QUESTION,
            status=ResponseStatus.PENDING,
            category=question.category,
            difficulty=question.difficulty,
            topic=question.topic,
            expected_concepts=list(question.key_concepts),
        )

    async def detail(self, *, user_id: uuid.UUID, session_id: uuid.UUID) -> SessionDetail:
        session = await self._repo.get_session(user_id, session_id)
        if session is None:
            raise NotFoundError("Interview session not found.")
        responses = await self._repo.responses(user_id, session.id)
        ids = [r.question_id for r in responses if r.question_id]
        return SessionDetail(session, responses, await self._repo.get_questions(user_id, ids))

    async def _locked(self, user_id: uuid.UUID, session_id: uuid.UUID) -> SessionDetail:
        session = await self._repo.get_session(user_id, session_id, for_update=True)
        if session is None:
            raise NotFoundError("Interview session not found.")
        if session.status is not SessionStatus.ACTIVE:
            raise ConflictError(
                "This interview session has ended.", code=ErrorCode.SESSION_NOT_ACTIVE
            )
        responses = await self._repo.responses(user_id, session.id)
        ids = [r.question_id for r in responses if r.question_id]
        return SessionDetail(session, responses, await self._repo.get_questions(user_id, ids))

    def _current(self, detail: SessionDetail, response_id: uuid.UUID) -> InterviewResponse:
        response = next((r for r in detail.responses if r.id == response_id), None)
        if response is None:
            raise NotFoundError("Question not found in this session.")
        if response.status is not ResponseStatus.PENDING:
            raise ConflictError(
                "This question was already answered or skipped.",
                code=ErrorCode.ANSWER_ALREADY_SUBMITTED,
            )
        return response

    async def answer(
        self, *, user_id: uuid.UUID, session_id: uuid.UUID, response_id: uuid.UUID, answer: str
    ) -> SessionDetail:
        text = answer.strip()
        if len(text) > self._settings.interview_answer_max_chars:
            raise AnswerTooLongError(
                f"Answers can be at most {self._settings.interview_answer_max_chars} characters."
            )
        await self._limiter.enforce(
            _policy("interview_answers_user", self._settings.interview_answers_per_hour),
            str(user_id),
        )
        detail = await self._locked(user_id, session_id)
        response = self._current(detail, response_id)
        response.answer_text = text
        response.answered_at = utcnow()
        follow_up = await self._evaluate(detail, response)
        await self._advance(detail, response, follow_up)
        await self._session.flush()
        return detail

    async def skip(
        self, *, user_id: uuid.UUID, session_id: uuid.UUID, response_id: uuid.UUID
    ) -> SessionDetail:
        detail = await self._locked(user_id, session_id)
        response = self._current(detail, response_id)
        response.status = ResponseStatus.SKIPPED
        await self._advance(detail, response)
        await self._session.flush()
        return detail

    async def retry_evaluation(
        self, *, user_id: uuid.UUID, session_id: uuid.UUID, response_id: uuid.UUID
    ) -> SessionDetail:
        session = await self._repo.get_session(user_id, session_id, for_update=True)
        if session is None:
            raise NotFoundError("Interview session not found.")
        responses = await self._repo.responses(user_id, session.id)
        ids = [r.question_id for r in responses if r.question_id]
        detail = SessionDetail(session, responses, await self._repo.get_questions(user_id, ids))
        response = next((r for r in responses if r.id == response_id), None)
        if response is None:
            raise NotFoundError("Question not found in this session.")
        if response.status is not ResponseStatus.EVALUATION_FAILED:
            raise ConflictError(
                "Only answers whose evaluation failed can be evaluated again.",
                code=ErrorCode.EVALUATION_NOT_RETRYABLE,
            )
        await self._evaluate(detail, response)
        if response.status is ResponseStatus.EVALUATION_FAILED:
            raise AppError(
                "The AI evaluator is unavailable right now. Your answer is saved; try again later.",
                code=ErrorCode.AI_UNAVAILABLE,
                status_code=503,
            )
        if session.status is SessionStatus.COMPLETED:
            session.summary = summarize(responses)
        else:
            self._maybe_complete(detail)
        await self._session.flush()
        return detail

    async def finish(self, *, user_id: uuid.UUID, session_id: uuid.UUID) -> SessionDetail:
        detail = await self._locked(user_id, session_id)
        for response in detail.responses:
            if response.status is ResponseStatus.PENDING:
                response.status = ResponseStatus.SKIPPED
        self._complete(detail)
        await self._session.flush()
        return detail

    async def delete_session(self, *, user_id: uuid.UUID, session_id: uuid.UUID) -> None:
        session = await self._repo.get_session(user_id, session_id, for_update=True)
        if session is None:
            raise NotFoundError("Interview session not found.")
        await self._repo.delete(session)

    async def _evaluate(self, detail: SessionDetail, response: InterviewResponse) -> str | None:
        """Evaluate and store; returns the evaluator's follow-up question, if any."""
        assert response.answer_text is not None
        question = detail.questions.get(response.question_id) if response.question_id else None
        parent = next((r for r in detail.responses if r.id == response.parent_response_id), None)
        response.evaluation_attempts += 1
        try:
            outcome = await self._evaluator.evaluate(
                QuestionForEvaluation(
                    question=response.question_text,
                    category=response.category,
                    difficulty=response.difficulty,
                    topic=response.topic,
                    expected_concepts=list(response.expected_concepts),
                    sample_answer=question.sample_answer if question and not parent else None,
                    follow_up_questions=list(question.follow_up_questions) if question else [],
                    is_follow_up=response.kind is ResponseKind.FOLLOW_UP,
                    target_role=detail.session.target_role,
                ),
                response.answer_text,
            )
        except LLMCallError as exc:
            logger.warning("answer_evaluation_failed", kind=exc.kind, detail=exc.detail)
            response.status = ResponseStatus.EVALUATION_FAILED
            response.evaluation_flags = ["evaluation_unavailable"]
            return None
        ev = outcome.evaluation
        response.status = ResponseStatus.EVALUATED
        response.criterion_scores = ev.scores.model_dump()
        response.overall_score = ev.scores.overall()
        response.technical_score = (
            float(ev.scores.technical_correctness)
            if ev.scores.technical_correctness is not None
            else None
        )
        response.communication_score = float(ev.scores.communication)
        response.feedback = ev.feedback
        response.strengths = list(ev.strengths)
        response.weaknesses = list(ev.weaknesses)
        response.improvements = list(ev.improvements)
        response.missing_concepts = list(ev.missing_concepts)
        response.example_answer = ev.example_answer
        response.evaluation_source = outcome.source
        response.evaluation_flags = outcome.flags
        response.evaluated_at = utcnow()
        return ev.follow_up_question

    async def _advance(
        self,
        detail: SessionDetail,
        answered: InterviewResponse,
        follow_up: str | None = None,
    ) -> None:
        session = detail.session
        order = max(r.order_index for r in detail.responses) + 1
        if (
            follow_up
            and answered.status is ResponseStatus.EVALUATED
            and answered.kind is ResponseKind.QUESTION
            and detail.follow_ups_used < session.max_follow_ups
        ):
            row = InterviewResponse(
                session_id=session.id,
                user_id=session.user_id,
                question_id=answered.question_id,
                question_text=follow_up[:1000],
                order_index=order,
                kind=ResponseKind.FOLLOW_UP,
                parent_response_id=answered.id,
                status=ResponseStatus.PENDING,
                category=answered.category,
                difficulty=answered.difficulty,
                topic=answered.topic,
                expected_concepts=list(answered.missing_concepts or answered.expected_concepts),
            )
            await self._repo.add(row)
            detail.responses.append(row)
            return
        session.current_index = detail.main_asked
        plan = [uuid.UUID(i) for i in session.question_plan]
        if detail.main_asked < len(plan):
            next_id = plan[detail.main_asked]
            questions = await self._repo.get_questions(session.user_id, [next_id])
            question = questions.get(next_id)
            if question is not None:
                detail.questions[question.id] = question
                row = self._ask(session, question, order_index=order)
                await self._repo.add(row)
                detail.responses.append(row)
                return
        self._maybe_complete(detail)

    def _maybe_complete(self, detail: SessionDetail) -> None:
        plan_done = detail.main_asked >= len(detail.session.question_plan)
        waiting = any(
            r.status in (ResponseStatus.PENDING, ResponseStatus.EVALUATION_FAILED)
            for r in detail.responses
        )
        if plan_done and not waiting:
            self._complete(detail)

    def _complete(self, detail: SessionDetail) -> None:
        session = detail.session
        session.status = SessionStatus.COMPLETED
        session.completed_at = utcnow()
        session.current_index = detail.main_asked
        session.summary = summarize(detail.responses)
        # Practised questions count as completed in the library.
        for response in detail.responses:
            question = detail.questions.get(response.question_id) if response.question_id else None
            if question and response.status is ResponseStatus.EVALUATED:
                question.is_completed = True

    # ================================================================== history & analytics

    async def list_sessions(
        self,
        *,
        user_id: uuid.UUID,
        status: SessionStatus | None,
        category: QuestionCategory | None,
        page: int,
        page_size: int,
    ) -> tuple[list[InterviewSession], int]:
        return await self._repo.list_sessions(
            user_id, status=status, category=category, page=page, page_size=page_size
        )

    async def analytics(self, *, user_id: uuid.UUID) -> dict[str, Any]:
        sessions = await self._repo.completed_sessions(user_id, limit=200)
        responses = await self._repo.evaluated_responses(user_id, [s.id for s in sessions])
        timeline = [
            {
                "session_id": str(s.id),
                "completed_at": s.completed_at.isoformat() if s.completed_at else None,
                "category": s.category.value if s.category else "mixed",
                "target_role": s.target_role,
                "overall": (s.summary or {}).get("overall"),
                "evaluated": (s.summary or {}).get("evaluated", 0),
            }
            for s in sessions
        ]
        scored = [t["overall"] for t in timeline if t["overall"] is not None]
        recent, earlier = scored[-3:], scored[-6:-3]
        trend = round(mean(recent) - mean(earlier), 1) if recent and earlier else None
        summary = summarize(responses)
        return {
            "sessions_completed": len(sessions),
            "answers_evaluated": len(responses),
            "overall": summary["overall"],
            "criteria": summary["criteria"],
            "by_category": summary["by_category"],
            "frequently_missed_concepts": summary["frequently_missed_concepts"],
            "trend": trend,
            "timeline": timeline,
            "disclaimer": DISCLAIMER,
        }

    async def compare(
        self, *, user_id: uuid.UUID, session_ids: list[uuid.UUID]
    ) -> list[InterviewSession]:
        unique = list(dict.fromkeys(session_ids))
        sessions = {s.id: s for s in await self._repo.get_sessions(user_id, unique)}
        if len(sessions) != len(unique):
            raise NotFoundError("Interview session not found.")
        if any(s.status is not SessionStatus.COMPLETED for s in sessions.values()):
            raise ConflictError(
                "Only completed sessions can be compared.", code=ErrorCode.SESSION_NOT_ACTIVE
            )
        return [sessions[i] for i in unique]


def _spread(
    questions: list[InterviewQuestion], categories: list[QuestionCategory], count: int
) -> list[InterviewQuestion]:
    """Round-robin across categories so a mixed session isn't all one topic."""
    pools = {c: [q for q in questions if q.category is c] for c in categories}
    picked: list[InterviewQuestion] = []
    while len(picked) < count and any(pools.values()):
        for c in categories:
            if pools[c] and len(picked) < count:
                picked.append(pools[c].pop(0))
    return picked


__all__ = [
    "DISCLAIMER",
    "GenerationSource",
    "InterviewService",
    "SessionDetail",
    "relevant_categories",
    "summarize",
]
