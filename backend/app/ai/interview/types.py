"""Value types for interview features. LLM outputs are validated against these models."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import Difficulty, QuestionCategory

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Sentence = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class ProjectRef(BaseModel):
    name: str
    technologies: list[str] = Field(default_factory=list)


class InterviewContext(BaseModel):
    """What questions are personalized from: the job, the resume and the analysis."""

    target_role: str
    company: str | None = None
    candidate_level: str | None = None
    job_level: str | None = None
    matched_skills: list[str] = Field(default_factory=list)
    partial_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    # taxonomy key -> "matched" | "partial" | "missing" (the strongest status)
    skill_status: dict[str, str] = Field(default_factory=dict)
    projects: list[ProjectRef] = Field(default_factory=list)
    experience: list[str] = Field(default_factory=list)


class GeneratedQuestion(BaseModel):
    """One interview question (LLM structured output, or the offline bank)."""

    model_config = ConfigDict(extra="ignore")

    question: str = Field(min_length=10, max_length=1000)
    category: QuestionCategory
    topic: ShortText
    difficulty: Difficulty
    why_asked: str = Field(min_length=1, max_length=600, description="Why this candidate gets it")
    expected_concepts: list[ShortText] = Field(min_length=1, max_length=10)
    sample_answer: str | None = Field(default=None, max_length=3000)
    follow_up_questions: list[Sentence] = Field(default_factory=list, max_length=4)


class QuestionBatch(BaseModel):
    questions: list[GeneratedQuestion] = Field(default_factory=list, max_length=30)


CRITERIA: tuple[str, ...] = (
    "technical_correctness",
    "problem_solving",
    "communication",
    "completeness",
    "relevance",
    "practical_understanding",
)

Score = Annotated[int, Field(ge=0, le=10)]


class CriterionScores(BaseModel):
    """0-10 per criterion; technical_correctness is null for HR and behavioral answers."""

    model_config = ConfigDict(extra="forbid")

    technical_correctness: Score | None
    problem_solving: Score
    communication: Score
    completeness: Score
    relevance: Score
    practical_understanding: Score

    def overall(self) -> float:
        values: list[int] = [v for v in self.model_dump().values() if v is not None]
        return round(sum(values) / len(values), 1)


class AnswerEvaluation(BaseModel):
    """Feedback on one answer (LLM structured output, or the offline heuristic)."""

    scores: CriterionScores
    feedback: str = Field(min_length=1, max_length=1500)
    strengths: list[Sentence] = Field(default_factory=list, max_length=5)
    weaknesses: list[Sentence] = Field(default_factory=list, max_length=5)
    missing_concepts: list[ShortText] = Field(default_factory=list, max_length=8)
    improvements: list[Sentence] = Field(default_factory=list, max_length=5)
    example_answer: str = Field(min_length=1, max_length=3000)
    follow_up_question: str | None = Field(default=None, max_length=600)


class QuestionForEvaluation(BaseModel):
    question: str
    category: QuestionCategory | None
    difficulty: Difficulty | None
    topic: str | None = None
    expected_concepts: list[str] = Field(default_factory=list)
    sample_answer: str | None = None
    follow_up_questions: list[str] = Field(default_factory=list)
    is_follow_up: bool = False
    target_role: str = ""


_PUNCT = re.compile(r"[^\w\s]")


def normalize_question(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(_PUNCT.sub(" ", folded).split())


def question_hash(text: str) -> str:
    """Duplicate key: case, punctuation and spacing differences don't make a new question."""
    return hashlib.sha256(normalize_question(text).encode("utf-8")).hexdigest()
