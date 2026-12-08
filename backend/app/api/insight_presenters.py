"""Model -> response conversions for skill gaps, roadmaps, questions and interviews."""

from __future__ import annotations

from app.ai.interview.categories import CATEGORIES
from app.models import InterviewQuestion, InterviewResponse, InterviewSession, Roadmap
from app.models import RoadmapMilestone as Milestone
from app.models.enums import (
    GapType,
    MilestoneLevel,
    MilestoneStatus,
    Priority,
    ResponseStatus,
    SessionStatus,
)
from app.schemas.interviews import (
    AnsweredQuestion,
    CategoryResponse,
    CurrentQuestion,
    QuestionResponse,
    SessionDetailResponse,
    SessionProgress,
    SessionSummaryResponse,
)
from app.schemas.roadmaps import (
    ExistingSkill,
    GapDetail,
    LevelProgress,
    MilestonePlanResponse,
    MilestoneResponse,
    RoadmapDetailResponse,
    RoadmapSummary,
    SkillGapReportResponse,
    resources,
)
from app.services.insights import GapView, SkillGapReport
from app.services.interviews import DISCLAIMER, SessionDetail, summarize
from app.services.roadmaps import RoadmapDetail

GAP_DISCLAIMER = (
    "Built from your analysis. Durations are estimates; links are official documentation and "
    "anything without a link is a search suggestion."
)
_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}


# ---------------------------------------------------------------------- skill gaps


def _gap(g: GapView) -> GapDetail:
    return GapDetail(
        skill=g.skill,
        gap_type=g.gap_type,
        priority=Priority(g.priority),
        why_it_matters=g.why_it_matters,
        job_evidence=g.job_evidence,
        current_status=g.current_status,
        current_evidence=g.current_evidence,
        resources=resources(g.resources),
        project_ideas=g.project_ideas,
        estimated_hours=g.estimated_hours,
        milestones=[
            MilestonePlanResponse(
                level=m.level,
                title=m.title,
                objectives=m.objectives,
                exercises=m.exercises,
                project=m.project,
                estimated_hours=m.estimated_hours,
            )
            for m in g.milestones
        ],
    )


def skill_gap_response(report: SkillGapReport) -> SkillGapReportResponse:
    ranked = sorted(report.gaps, key=lambda g: _PRIORITY_RANK.get(g.priority, 3))
    return SkillGapReportResponse(
        analysis_id=report.analysis.id,
        target_role=report.target_role,
        candidate_level=report.candidate_level,
        existing_skills=[
            ExistingSkill(
                skill=m.skill,
                requirement_type=m.requirement_type.value,
                evidence=(m.evidence[0].get("quote") if m.evidence else None),
            )
            for m in report.existing
        ],
        missing_required=[_gap(g) for g in report.by_type(GapType.MISSING_REQUIRED)],
        missing_preferred=[_gap(g) for g in report.by_type(GapType.MISSING_PREFERRED)],
        partial=[_gap(g) for g in report.by_type(GapType.PARTIAL)],
        needs_evidence=[_gap(g) for g in report.by_type(GapType.NEEDS_EVIDENCE)],
        suggested_to_learn=list(dict.fromkeys(g.skill for g in ranked))[:5],
        catalog_version=report.catalog_version,
        disclaimer=GAP_DISCLAIMER,
    )


# ---------------------------------------------------------------------- roadmaps


def _progress(completed: int, total: int) -> float | None:
    return round(completed / total, 3) if total else None


def roadmap_summary(roadmap: Roadmap, completed: int, total: int) -> RoadmapSummary:
    return RoadmapSummary(
        id=roadmap.id,
        analysis_id=roadmap.analysis_id,
        title=roadmap.title,
        target_role=roadmap.target_role,
        candidate_level=roadmap.candidate_level,
        completed=completed,
        total=total,
        progress=_progress(completed, total),
        created_at=roadmap.created_at,
        updated_at=roadmap.updated_at,
    )


def milestone_response(m: Milestone) -> MilestoneResponse:
    return MilestoneResponse(
        id=m.id,
        skill=m.skill,
        level=m.level,
        priority=m.priority,
        order_index=m.order_index,
        title=m.title,
        objectives=list(m.objectives),
        current_evidence=m.current_evidence,
        reason=m.reason,
        exercises=list(m.exercises),
        project=m.project,
        estimated_hours=m.estimated_hours,
        resources=resources(list(m.resources)),
        status=m.status,
        completed_at=m.completed_at,
        notes=m.notes,
        source=m.source,
    )


def roadmap_detail(detail: RoadmapDetail, *, reused: bool = False) -> RoadmapDetailResponse:
    ms = detail.milestones
    total = len(ms)
    completed = detail.completed
    base = roadmap_summary(detail.roadmap, completed, total)
    return RoadmapDetailResponse(
        **base.model_dump(),
        note=(detail.roadmap.summary or {}).get("note"),
        estimated_hours_total=sum(m.estimated_hours or 0 for m in ms),
        estimated_hours_remaining=sum(
            m.estimated_hours or 0 for m in ms if m.status is MilestoneStatus.OPEN
        ),
        levels=[
            LevelProgress(
                level=level,
                completed=sum(
                    1 for m in ms if m.level is level and m.status is MilestoneStatus.COMPLETED
                ),
                total=sum(1 for m in ms if m.level is level),
            )
            for level in MilestoneLevel
        ],
        milestones=[milestone_response(m) for m in ms],
        reused=reused,
    )


# ---------------------------------------------------------------------- questions


def categories_response() -> list[CategoryResponse]:
    return [
        CategoryResponse(
            key=key, label=info.label, kind="personal" if info.personal else "technical"
        )
        for key, info in CATEGORIES.items()
    ]


def question_response(q: InterviewQuestion) -> QuestionResponse:
    return QuestionResponse(
        id=q.id,
        analysis_id=q.analysis_id,
        category=q.category,
        category_label=CATEGORIES[q.category].label,
        difficulty=q.difficulty,
        topic=q.topic,
        question=q.question,
        why_asked=q.rationale,
        expected_concepts=list(q.key_concepts),
        sample_answer=q.sample_answer,
        follow_up_questions=list(q.follow_up_questions),
        is_saved=q.is_saved,
        is_completed=q.is_completed,
        source=q.source,
        created_at=q.created_at,
    )


# ---------------------------------------------------------------------- interviews


def session_summary(s: InterviewSession) -> SessionSummaryResponse:
    summary = s.summary or {}
    return SessionSummaryResponse(
        id=s.id,
        status=s.status,
        mode=s.mode,
        target_role=s.target_role,
        category=s.category,
        difficulty=s.difficulty,
        duration_minutes=s.duration_minutes,
        analysis_id=s.analysis_id,
        overall=summary.get("overall"),
        evaluated=int(summary.get("evaluated", 0)),
        created_at=s.created_at,
        completed_at=s.completed_at,
    )


def _answered(r: InterviewResponse) -> AnsweredQuestion:
    evaluated = r.status is ResponseStatus.EVALUATED
    return AnsweredQuestion(
        response_id=r.id,
        order_index=r.order_index,
        kind=r.kind,
        parent_response_id=r.parent_response_id,
        question=r.question_text,
        category=r.category,
        difficulty=r.difficulty,
        topic=r.topic,
        status=r.status,
        answer=r.answer_text,
        expected_concepts=list(r.expected_concepts),
        criterion_scores=dict(r.criterion_scores) if evaluated else {},
        overall_score=r.overall_score if evaluated else None,
        feedback=r.feedback,
        strengths=list(r.strengths),
        weaknesses=list(r.weaknesses),
        missing_concepts=list(r.missing_concepts),
        improvements=list(r.improvements),
        example_answer=r.example_answer,
        evaluation_source=r.evaluation_source,
        flags=list(r.evaluation_flags),
        answered_at=r.answered_at,
        evaluated_at=r.evaluated_at,
    )


def session_detail(detail: SessionDetail) -> SessionDetailResponse:
    s = detail.session
    current = detail.current
    summary = s.summary if s.status is SessionStatus.COMPLETED else summarize(detail.responses)
    base = session_summary(s).model_dump()
    base["overall"] = summary.get("overall")
    base["evaluated"] = int(summary.get("evaluated", 0))
    return SessionDetailResponse(
        **base,
        progress=SessionProgress(
            planned_questions=len(s.question_plan),
            asked_questions=detail.main_asked,
            answered=sum(1 for r in detail.responses if r.answer_text is not None),
            follow_ups_used=detail.follow_ups_used,
            max_follow_ups=s.max_follow_ups,
        ),
        current=(
            CurrentQuestion(
                response_id=current.id,
                order_index=current.order_index,
                kind=current.kind,
                question=current.question_text,
                category=current.category,
                difficulty=current.difficulty,
                topic=current.topic,
            )
            if current
            else None
        ),
        # The pending question never leaks expected concepts or a sample answer.
        answered=[_answered(r) for r in detail.responses if r.status is not ResponseStatus.PENDING],
        summary=summary,
        disclaimer=DISCLAIMER,
    )
