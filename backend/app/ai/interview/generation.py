"""Question generation: LLM (structured output, validated) with the offline bank as fallback."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from langchain_core.language_models import BaseChatModel

from app.ai.interview.bank import TemplateQuestionGenerator
from app.ai.interview.categories import CATEGORIES
from app.ai.interview.types import GeneratedQuestion, InterviewContext, QuestionBatch, question_hash
from app.ai.prompts.interview import QUESTION_PROMPT, wrap
from app.ai.structured import LLMCallError, invoke_structured
from app.core.logging import get_logger
from app.models.enums import Difficulty, GenerationSource, QuestionCategory

logger = get_logger(__name__)
MAX_ATTEMPTS = 2


@dataclass(slots=True)
class SourcedQuestion:
    question: GeneratedQuestion
    source: GenerationSource


@dataclass(slots=True)
class GenerationOutcome:
    questions: list[SourcedQuestion] = field(default_factory=list)
    model: str = ""
    degraded: bool = False  # the LLM was tried and failed; the bank filled in
    error_kind: str | None = None


def validate_generated(
    questions: list[GeneratedQuestion],
    categories: list[QuestionCategory],
    difficulty: Difficulty | None,
    exclude: set[str],
) -> list[GeneratedQuestion]:
    """Keep requested categories/difficulty; drop duplicates (in the batch or in `exclude`)."""
    allowed = set(categories)
    seen = set(exclude)
    kept = []
    for q in questions:
        if q.category not in allowed or (difficulty is not None and q.difficulty is not difficulty):
            continue
        key = question_hash(q.question)
        if key in seen:
            continue
        seen.add(key)
        if CATEGORIES[q.category].personal:
            q = q.model_copy(update={"sample_answer": None})  # depends on the candidate's life
        kept.append(q)
    return kept


class QuestionGenerator:
    def __init__(
        self,
        model: BaseChatModel | None,
        *,
        model_name: str,
        timeout_s: float,
        template: TemplateQuestionGenerator | None = None,
    ) -> None:
        self._model = model
        self._model_name = model_name
        self._timeout_s = timeout_s
        self._template = template or TemplateQuestionGenerator()

    async def generate(
        self,
        context: InterviewContext,
        categories: list[QuestionCategory],
        difficulty: Difficulty | None,
        count: int,
        exclude: set[str],
        avoid: list[str],
    ) -> GenerationOutcome:
        outcome = GenerationOutcome(model=self._model_name if self._model else "question-bank")
        if self._model is not None:
            try:
                llm = await self._from_llm(context, categories, difficulty, count, exclude, avoid)
                outcome.questions = [SourcedQuestion(q, GenerationSource.LLM) for q in llm]
            except LLMCallError as exc:
                logger.warning("question_generation_failed", kind=exc.kind, detail=exc.detail)
                outcome.degraded = True
                outcome.error_kind = exc.kind
        missing = count - len(outcome.questions)
        if missing > 0:
            taken = exclude | {question_hash(s.question.question) for s in outcome.questions}
            extra = self._template.generate(context, categories, difficulty, missing, taken)
            outcome.questions += [SourcedQuestion(q, GenerationSource.TEMPLATE) for q in extra]
        return outcome

    async def _from_llm(
        self,
        context: InterviewContext,
        categories: list[QuestionCategory],
        difficulty: Difficulty | None,
        count: int,
        exclude: set[str],
        avoid: list[str],
    ) -> list[GeneratedQuestion]:
        assert self._model is not None
        feedback = ""
        last: LLMCallError | None = None
        for _ in range(MAX_ATTEMPTS):
            try:
                batch = await invoke_structured(
                    self._model,
                    QUESTION_PROMPT,
                    QuestionBatch,
                    {
                        "categories": ", ".join(c.value for c in categories),
                        "difficulty": difficulty.value if difficulty else "mixed",
                        "count": count,
                        "candidate": wrap("candidate", context.model_dump_json(indent=1)),
                        "avoid": wrap("avoid", json.dumps(avoid[:40], ensure_ascii=False)),
                        "feedback": feedback,
                    },
                    timeout_s=self._timeout_s,
                )
            except LLMCallError as exc:
                last = exc
                if exc.kind != "invalid_output":
                    raise
                feedback = "\n\nYour previous output did not match the required schema. Try again."
                continue
            kept = validate_generated(batch.questions, categories, difficulty, exclude)
            return kept[:count]
        assert last is not None
        raise last
