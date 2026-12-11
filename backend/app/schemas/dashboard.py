"""Dashboard summary: every number is computed from the user's own rows."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models.enums import AnalysisStatus, SessionStatus


class DashboardCounts(BaseModel):
    resumes: int
    job_descriptions: int
    analyses: int
    roadmaps: int
    questions: int
    questions_practised: int
    interviews_completed: int
    milestones: int
    milestones_completed: int


class RecentAnalysis(BaseModel):
    id: uuid.UUID
    status: AnalysisStatus
    overall_score: float | None
    job_title: str | None
    company_name: str | None
    resume_title: str | None
    created_at: datetime


class ScorePoint(BaseModel):
    analysis_id: uuid.UUID
    completed_at: datetime | None
    overall_score: float


class RecentInterview(BaseModel):
    id: uuid.UUID
    status: SessionStatus
    target_role: str
    overall: float | None
    created_at: datetime


class DashboardSummary(BaseModel):
    counts: DashboardCounts
    average_score: float | None
    best_score: float | None
    completed_analyses: int
    roadmap_progress: float | None
    recent_analyses: list[RecentAnalysis]
    score_history: list[ScorePoint]
    recent_interviews: list[RecentInterview]
