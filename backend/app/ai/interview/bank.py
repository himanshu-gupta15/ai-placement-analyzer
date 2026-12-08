"""Offline question generator: selects and personalizes questions from the curated bank.

Used with the offline LLM provider and as the fallback when the LLM fails. It never
claims to be AI output: questions are stored with source "template".
"""

from __future__ import annotations

import string
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.ai.interview.categories import CATEGORIES
from app.ai.interview.types import GeneratedQuestion, InterviewContext, question_hash
from app.ai.skills.taxonomy import get_taxonomy
from app.models.enums import Difficulty, QuestionCategory

_PATH = Path(__file__).with_name("question_bank.yaml")
_DIFFICULTY_ORDER = {Difficulty.EASY: 0, Difficulty.MEDIUM: 1, Difficulty.HARD: 2}


@dataclass(frozen=True, slots=True)
class BankEntry:
    category: QuestionCategory
    difficulty: Difficulty
    topic: str
    question: str
    concepts: tuple[str, ...]
    follow_ups: tuple[str, ...]
    sample_answer: str | None

    @property
    def placeholders(self) -> set[str]:
        texts = [self.question, *self.follow_ups]
        return {name for text in texts for _, name, _, _ in string.Formatter().parse(text) if name}


@dataclass(frozen=True, slots=True)
class QuestionBank:
    version: str
    entries: dict[QuestionCategory, list[BankEntry]] = field(default_factory=dict)


@lru_cache(maxsize=1)
def get_bank() -> QuestionBank:
    data: dict[str, Any] = yaml.safe_load(_PATH.read_text(encoding="utf-8"))
    entries: dict[QuestionCategory, list[BankEntry]] = {}
    for key, items in data["questions"].items():
        category = QuestionCategory(key)
        entries[category] = [
            BankEntry(
                category=category,
                difficulty=Difficulty(item["difficulty"]),
                topic=item["topic"],
                question=item["question"],
                concepts=tuple(item["concepts"]),
                follow_ups=tuple(item.get("follow_ups", [])),
                sample_answer=item.get("sample_answer"),
            )
            for item in items
        ]
    missing = set(QuestionCategory) - set(entries)
    if missing:
        raise ValueError(f"question bank has no entries for: {sorted(missing)}")
    return QuestionBank(version=str(data["version"]), entries=entries)


def why_asked(category: QuestionCategory, context: InterviewContext) -> str:
    """A truthful, specific reason based on the job and resume."""
    info = CATEGORIES[category]
    role = context.target_role or "this role"
    if category is QuestionCategory.PROJECT:
        return f"Interviewers for {role} usually dig into projects on your resume."
    if category is QuestionCategory.HR:
        return f"A standard screening question for {role}; prepare a specific, honest answer."
    if category is QuestionCategory.BEHAVIORAL:
        return "Behavioral questions check how you work with others; answer with STAR examples."
    taxonomy = get_taxonomy()
    for status, phrase in (
        ("missing", "The job asks for {skill}, which your resume doesn't show yet"),
        ("partial", "The job asks for {skill}; your resume lists it without much evidence"),
        ("matched", "The job asks for {skill} and your resume shows it, so expect depth"),
    ):
        for key in info.skills:
            if context.skill_status.get(key) == status:
                return phrase.format(skill=taxonomy.skills[key].name) + "."
    if info.core:
        return f"A core computer-science topic commonly asked in {role} interviews."
    return f"Related to the technologies around {role}."


class TemplateQuestionGenerator:
    """Deterministic selection from the bank, personalized with the candidate's context."""

    source = "template"
    model_name = "question-bank"

    def __init__(self, bank: QuestionBank | None = None) -> None:
        self._bank = bank or get_bank()

    @property
    def version(self) -> str:
        return self._bank.version

    def generate(
        self,
        context: InterviewContext,
        categories: list[QuestionCategory],
        difficulty: Difficulty | None,
        count: int,
        exclude: set[str],
    ) -> list[GeneratedQuestion]:
        """Up to `count` new questions, spread across categories (round robin)."""
        pools = {c: list(self._candidates(c, context, difficulty)) for c in categories}
        seen = set(exclude)
        out: list[GeneratedQuestion] = []
        while len(out) < count and any(pools.values()):
            for category in categories:
                pool = pools[category]
                while pool:
                    candidate = pool.pop(0)
                    key = question_hash(candidate.question)
                    if key not in seen:
                        seen.add(key)
                        out.append(candidate)
                        break
                if len(out) >= count:
                    break
        return out

    def _candidates(
        self, category: QuestionCategory, context: InterviewContext, difficulty: Difficulty | None
    ) -> list[GeneratedQuestion]:
        entries = list(self._bank.entries[category])
        if difficulty is not None:
            entries.sort(
                key=lambda e: abs(_DIFFICULTY_ORDER[e.difficulty] - _DIFFICULTY_ORDER[difficulty])
            )
            entries = [e for e in entries if e.difficulty is difficulty] or entries[:1]
        reason = why_asked(category, context)
        result: list[GeneratedQuestion] = []
        fills = _fills(context)
        # Pass k uses a rotated subject per entry, so consecutive questions vary the project.
        pairs = [
            (entry, fills[(i + k) % len(fills)])
            for k in range(len(fills))
            for i, entry in enumerate(entries)
        ]
        for entry, values in pairs:
            if not entry.placeholders <= set(values):
                continue  # e.g. a project question for a resume without projects
            result.append(
                GeneratedQuestion(
                    question=entry.question.format(**values),
                    category=category,
                    topic=entry.topic,
                    difficulty=entry.difficulty,
                    why_asked=reason,
                    expected_concepts=list(entry.concepts),
                    sample_answer=entry.sample_answer,
                    follow_up_questions=[f.format(**values) for f in entry.follow_ups],
                )
            )
        return result


def _fills(context: InterviewContext) -> list[dict[str, str]]:
    """Placeholder values: one set per project (so project questions vary), at least one."""
    base: dict[str, str] = {
        "role": context.target_role or "this",
        "company": context.company or "this company",
    }
    skills = context.missing_skills or context.partial_skills or context.matched_skills
    if skills:
        base["skill"] = skills[0]
    subjects = [(p.name, ", ".join(p.technologies[:4])) for p in context.projects if p.name]
    subjects += [(e, "") for e in context.experience]
    fills = []
    for name, tech in subjects[:4]:
        values = {**base, "project": name}
        if tech:
            values["project_tech"] = tech
        fills.append(values)
    return fills or [base]
