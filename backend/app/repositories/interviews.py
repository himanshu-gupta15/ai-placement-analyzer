"""Data access for interview questions, sessions and responses (owner-scoped)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import InterviewQuestion, InterviewResponse, InterviewSession
from app.models.enums import (
    Difficulty,
    QuestionCategory,
    ResponseStatus,
    SessionStatus,
)


@dataclass(frozen=True, slots=True)
class QuestionFilters:
    analysis_id: uuid.UUID | None = None
    categories: tuple[QuestionCategory, ...] = ()
    difficulty: Difficulty | None = None
    is_saved: bool | None = None
    is_completed: bool | None = None
    search: str | None = None


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class InterviewRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------ questions

    def _question_query(self, user_id: uuid.UUID, filters: QuestionFilters) -> Select[Any]:
        conditions: list[Any] = [InterviewQuestion.user_id == user_id]
        if filters.analysis_id is not None:
            conditions.append(InterviewQuestion.analysis_id == filters.analysis_id)
        if filters.categories:
            conditions.append(InterviewQuestion.category.in_(filters.categories))
        if filters.difficulty is not None:
            conditions.append(InterviewQuestion.difficulty == filters.difficulty)
        if filters.is_saved is not None:
            conditions.append(InterviewQuestion.is_saved.is_(filters.is_saved))
        if filters.is_completed is not None:
            conditions.append(InterviewQuestion.is_completed.is_(filters.is_completed))
        if filters.search:
            pattern = f"%{_escape_like(filters.search.strip())}%"
            conditions.append(
                or_(
                    InterviewQuestion.question.ilike(pattern, escape="\\"),
                    InterviewQuestion.topic.ilike(pattern, escape="\\"),
                )
            )
        return select(InterviewQuestion).where(*conditions)

    async def list_questions(
        self, user_id: uuid.UUID, filters: QuestionFilters, *, page: int, page_size: int
    ) -> tuple[list[InterviewQuestion], int]:
        query = self._question_query(user_id, filters)
        total = (
            await self._session.execute(select(func.count()).select_from(query.subquery()))
        ).scalar_one()
        rows = await self._session.execute(
            query.order_by(InterviewQuestion.created_at.desc(), InterviewQuestion.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows.scalars()), int(total)

    async def question_counts(self, user_id: uuid.UUID, filters: QuestionFilters) -> dict[str, int]:
        sub = self._question_query(user_id, filters).subquery()
        row = (
            await self._session.execute(
                select(
                    func.count(),
                    func.count().filter(sub.c.is_saved.is_(True)),
                    func.count().filter(sub.c.is_completed.is_(True)),
                ).select_from(sub)
            )
        ).one()
        return {"total": int(row[0]), "saved": int(row[1]), "completed": int(row[2])}

    async def get_question(
        self, user_id: uuid.UUID, question_id: uuid.UUID
    ) -> InterviewQuestion | None:
        result = await self._session.execute(
            select(InterviewQuestion).where(
                InterviewQuestion.id == question_id, InterviewQuestion.user_id == user_id
            )
        )
        return result.scalar_one_or_none()

    async def get_questions(
        self, user_id: uuid.UUID, ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, InterviewQuestion]:
        if not ids:
            return {}
        rows = await self._session.execute(
            select(InterviewQuestion).where(
                InterviewQuestion.user_id == user_id, InterviewQuestion.id.in_(ids)
            )
        )
        return {q.id: q for q in rows.scalars()}

    async def existing(
        self, user_id: uuid.UUID, analysis_id: uuid.UUID | None
    ) -> list[tuple[str, str]]:
        """(question_hash, question) already stored for this user and analysis."""
        condition = (
            InterviewQuestion.analysis_id == analysis_id
            if analysis_id is not None
            else InterviewQuestion.analysis_id.is_(None)
        )
        rows = await self._session.execute(
            select(InterviewQuestion.question_hash, InterviewQuestion.question).where(
                InterviewQuestion.user_id == user_id, condition
            )
        )
        return [(row[0], row[1]) for row in rows.all()]

    async def insert_questions(self, rows: list[dict[str, Any]]) -> list[uuid.UUID]:
        """Insert, skipping duplicates (a concurrent request may have stored the same one)."""
        if not rows:
            return []
        result = await self._session.execute(
            insert(InterviewQuestion)
            .values(rows)
            .on_conflict_do_nothing(
                constraint="uq_interview_questions_user_id_analysis_id_question_hash"
            )
            .returning(InterviewQuestion.id)
        )
        return [row[0] for row in result.all()]

    async def delete(self, row: Any) -> None:
        await self._session.delete(row)
        await self._session.flush()

    # ------------------------------------------------------------------ sessions

    async def get_session(
        self, user_id: uuid.UUID, session_id: uuid.UUID, *, for_update: bool = False
    ) -> InterviewSession | None:
        stmt = select(InterviewSession).where(
            InterviewSession.id == session_id, InterviewSession.user_id == user_id
        )
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_sessions(
        self, user_id: uuid.UUID, ids: list[uuid.UUID]
    ) -> list[InterviewSession]:
        rows = await self._session.execute(
            select(InterviewSession).where(
                InterviewSession.user_id == user_id, InterviewSession.id.in_(ids)
            )
        )
        return list(rows.scalars())

    async def list_sessions(
        self,
        user_id: uuid.UUID,
        *,
        status: SessionStatus | None,
        category: QuestionCategory | None,
        page: int,
        page_size: int,
    ) -> tuple[list[InterviewSession], int]:
        conditions: list[Any] = [InterviewSession.user_id == user_id]
        if status is not None:
            conditions.append(InterviewSession.status == status)
        if category is not None:
            conditions.append(InterviewSession.category == category)
        total = (
            await self._session.execute(
                select(func.count()).select_from(InterviewSession).where(*conditions)
            )
        ).scalar_one()
        rows = await self._session.execute(
            select(InterviewSession)
            .where(*conditions)
            .order_by(InterviewSession.created_at.desc(), InterviewSession.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows.scalars()), int(total)

    async def completed_sessions(self, user_id: uuid.UUID, limit: int) -> list[InterviewSession]:
        rows = await self._session.execute(
            select(InterviewSession)
            .where(
                InterviewSession.user_id == user_id,
                InterviewSession.status == SessionStatus.COMPLETED,
            )
            .order_by(InterviewSession.completed_at.asc(), InterviewSession.id)
            .limit(limit)
        )
        return list(rows.scalars())

    async def responses(self, user_id: uuid.UUID, session_id: uuid.UUID) -> list[InterviewResponse]:
        rows = await self._session.execute(
            select(InterviewResponse)
            .where(InterviewResponse.session_id == session_id, InterviewResponse.user_id == user_id)
            .order_by(InterviewResponse.order_index)
        )
        return list(rows.scalars())

    async def response(
        self, user_id: uuid.UUID, session_id: uuid.UUID, response_id: uuid.UUID
    ) -> InterviewResponse | None:
        result = await self._session.execute(
            select(InterviewResponse)
            .where(
                InterviewResponse.id == response_id,
                InterviewResponse.session_id == session_id,
                InterviewResponse.user_id == user_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def evaluated_responses(
        self, user_id: uuid.UUID, session_ids: list[uuid.UUID]
    ) -> list[InterviewResponse]:
        if not session_ids:
            return []
        rows = await self._session.execute(
            select(InterviewResponse).where(
                InterviewResponse.user_id == user_id,
                InterviewResponse.session_id.in_(session_ids),
                InterviewResponse.status == ResponseStatus.EVALUATED,
            )
        )
        return list(rows.scalars())

    async def add(self, *rows: Any) -> None:
        self._session.add_all(rows)
        await self._session.flush()
