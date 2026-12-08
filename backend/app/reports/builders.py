"""Report content: resume analysis, skill gaps, learning roadmap, mock interview."""

from __future__ import annotations

from typing import Any

from app.ai.interview.categories import CATEGORIES
from app.models import InterviewQuestion
from app.models.enums import MilestoneLevel, MilestoneStatus, ResponseStatus
from app.reports.pdf import bullets, esc, render_pdf, table
from app.services.analyses import AnalysisDetail
from app.services.insights import GapView, SkillGapReport
from app.services.interviews import SessionDetail
from app.services.roadmaps import RoadmapDetail

_CRITERIA_LABELS = {
    "technical_correctness": "Technical correctness",
    "problem_solving": "Problem-solving",
    "communication": "Communication",
    "completeness": "Completeness",
    "relevance": "Relevance",
    "practical_understanding": "Practical understanding",
}


def _gaps_html(gaps: list[GapView]) -> str:
    if not gaps:
        return "<p>No skill gaps were found for this job description.</p>"
    parts = [
        table(
            ["Skill", "Gap", "Priority", "Your resume", "Estimated effort"],
            [
                [
                    g.skill,
                    g.gap_type.value.replace("_", " "),
                    g.priority,
                    g.current_evidence,
                    f"about {g.estimated_hours} h (estimate)",
                ]
                for g in gaps
            ],
        )
    ]
    for g in gaps:
        parts.append(f"<h3>{esc(g.skill)}</h3><p>{esc(g.why_it_matters)}</p>")
        if g.job_evidence:
            parts.append(f'<p class="muted">Job description: "{esc(g.job_evidence[0])}"</p>')
        if g.project_ideas:
            parts.append("<p><b>Project ideas</b></p>" + bullets(g.project_ideas[:2]))
        resources = [
            f"{r['title']} ({r['url']})" if r.get("url") else r["title"] for r in g.resources
        ]
        parts.append("<p><b>Resources</b></p>" + bullets(resources))
    return "".join(parts)


def _milestones_html(detail: RoadmapDetail) -> str:
    if not detail.milestones:
        return "<p>No milestones yet.</p>"
    parts = []
    for level in MilestoneLevel:
        items = [m for m in detail.milestones if m.level is level]
        if not items:
            continue
        parts.append(f"<h2>{esc(level.value.title())}</h2>")
        for m in items:
            done = "Completed" if m.status is MilestoneStatus.COMPLETED else "Open"
            hours = f", about {m.estimated_hours} h" if m.estimated_hours else ""
            parts.append(
                f"<h3>{esc(m.title)}</h3>"
                f'<p class="muted">{esc(m.skill)} · {esc(m.priority.value)} priority · '
                f"{esc(done)}{esc(hours)}</p>"
            )
            if m.reason:
                parts.append(f"<p>{esc(m.reason)}</p>")
            if m.current_evidence:
                parts.append(f'<p class="muted">Now: {esc(m.current_evidence)}</p>')
            parts.append("<p><b>Objectives</b></p>" + bullets(m.objectives))
            if m.exercises:
                parts.append("<p><b>Practice</b></p>" + bullets(m.exercises))
            if m.project:
                parts.append(f"<p><b>Project:</b> {esc(m.project)}</p>")
            if m.notes:
                parts.append(f"<p><b>Your notes:</b> {esc(m.notes)}</p>")
    return "".join(parts)


def _questions_html(questions: list[InterviewQuestion]) -> str:
    if not questions:
        return ""
    parts = ["<h2>Interview practice questions</h2>"]
    for q in questions:
        parts.append(
            f"<h3>{esc(q.question)}</h3>"
            f'<p class="muted">{esc(CATEGORIES[q.category].label)} · {esc(q.difficulty.value)} · '
            f"{esc(q.topic)}</p>"
        )
        if q.rationale:
            parts.append(f"<p>Why: {esc(q.rationale)}</p>")
        if q.key_concepts:
            parts.append(f"<p>Expected concepts: {esc(', '.join(q.key_concepts))}</p>")
    return "".join(parts)


def analysis_pdf(
    detail: AnalysisDetail,
    gaps: SkillGapReport | None,
    questions: list[InterviewQuestion],
    roadmap: RoadmapDetail | None,
) -> bytes:
    a = detail.analysis
    breakdown: dict[str, Any] = a.score_breakdown or {}
    narrative = breakdown.get("narrative") or {}
    body = [
        f'<p class="score">{esc(a.overall_score)} / 100</p>',
        f"<p>Confidence: {esc(a.confidence.value if a.confidence else '-')}</p>",
        f'<p class="note">{esc(breakdown.get("disclaimer", ""))}</p>',
        "<h2>Summary</h2>",
        f"<p>{esc(a.summary or '')}</p>",
    ]
    if narrative.get("strengths"):
        body.append("<h3>Strengths</h3>" + bullets(s["point"] for s in narrative["strengths"]))
    body.append("<h2>Score breakdown</h2>")
    body.append(
        table(
            ["Component", "Weight", "Score", "Note"],
            [
                [
                    c["label"],
                    f"{c.get('effective_weight', 0):.1f}",
                    f"{100 * float(c['score']):.0f}" if c.get("evaluable") else "not assessed",
                    c.get("note") or "",
                ]
                for c in breakdown.get("components", [])
            ],
        )
    )
    body.append("<h2>Skills and evidence</h2>")
    body.append(
        table(
            ["Skill", "Type", "Status", "Evidence from your resume"],
            [
                [
                    m.skill,
                    m.requirement_type.value,
                    m.match_status.value,
                    (m.evidence[0]["quote"][:160] if m.evidence else m.explanation or ""),
                ]
                for m in detail.matches
            ],
        )
    )
    if detail.recommendations:
        body.append("<h2>Recommendations</h2>")
        body.append(
            bullets(f"[{r.priority.value}] {r.title}: {r.detail}" for r in detail.recommendations)
        )
    body.append("<h2>Skill gaps</h2>")
    body.append(_gaps_html(gaps.gaps if gaps else []))
    if roadmap is not None:
        body.append(f"<h2>Learning roadmap: {esc(roadmap.roadmap.title)}</h2>")
        body.append(
            f"<p>{roadmap.completed} of {len(roadmap.milestones)} milestones completed.</p>"
        )
        body.append(_milestones_html(roadmap))
    body.append(_questions_html(questions))
    body.append(
        f'<p class="muted">Scoring {esc(a.scoring_version)}, prompts {esc(a.prompt_version)}, '
        f"embeddings {esc(a.embedding_provider)}/{esc(a.embedding_model)}. "
        f"Explanations: {esc(narrative.get('source', 'template'))}.</p>"
    )
    role = detail.job_title or "job description"
    subtitle = (
        f"{detail.resume_title or 'Resume'} (version {detail.resume_version_number}) vs {role}"
        + (f" at {detail.company_name}" if detail.company_name else "")
    )
    return render_pdf("Resume analysis report", "".join(body), subtitle=subtitle)


def skill_gap_pdf(report: SkillGapReport) -> bytes:
    body = [
        f"<p>Target role: {esc(report.target_role or '-')}. "
        f"Your experience level (from the resume): {esc(report.candidate_level or '-')}.</p>",
        "<h2>Skills you already show</h2>",
        bullets(m.skill for m in report.existing) or "<p>None found.</p>",
        "<h2>Gaps</h2>",
        _gaps_html(report.gaps),
        '<p class="note">Durations are estimates. Links are official documentation; anything '
        "without a link is a search suggestion, not a verified resource.</p>",
    ]
    return render_pdf("Skill-gap analysis", "".join(body), subtitle=report.target_role)


def roadmap_pdf(detail: RoadmapDetail) -> bytes:
    total = len(detail.milestones)
    hours = sum(m.estimated_hours or 0 for m in detail.milestones)
    body = [
        f"<p>{detail.completed} of {total} milestones completed. "
        f"Total estimated effort: about {hours} hours.</p>",
        f'<p class="note">{esc((detail.roadmap.summary or {}).get("note", ""))}</p>',
        _milestones_html(detail),
    ]
    return render_pdf(detail.roadmap.title, "".join(body), subtitle=detail.roadmap.target_role)


def interview_pdf(detail: SessionDetail, summary: dict[str, Any]) -> bytes:
    s = detail.session
    category = CATEGORIES[s.category].label if s.category else "Mixed"
    overall = summary.get("overall")
    body = [
        f"<p>Role: {esc(s.target_role)} · {esc(category)} · {esc(s.difficulty.value)} · "
        f"{s.duration_minutes} minutes · status {esc(s.status.value)}</p>",
        f'<p class="score">{esc("-" if overall is None else overall)} / 10</p>',
        f'<p class="note">{esc(summary.get("disclaimer", ""))}</p>',
        f"<p>{summary.get('evaluated', 0)} answers evaluated, {summary.get('skipped', 0)} skipped"
        f", {summary.get('unevaluated', 0)} awaiting evaluation.</p>",
        "<h2>By criterion</h2>",
        table(
            ["Criterion", "Average (0-10)"],
            [
                [_CRITERIA_LABELS.get(k, k), "-" if v is None else v]
                for k, v in (summary.get("criteria") or {}).items()
            ],
        ),
    ]
    if summary.get("frequently_missed_concepts"):
        body.append("<h3>Concepts to review</h3>" + bullets(summary["frequently_missed_concepts"]))
    body.append("<h2>Questions and feedback</h2>")
    for r in detail.responses:
        kind = "Follow-up" if r.kind.value == "follow_up" else "Question"
        body.append(f"<h3>{esc(kind)}: {esc(r.question_text)}</h3>")
        if r.status is ResponseStatus.SKIPPED:
            body.append('<p class="muted">Not answered (skipped). Not scored.</p>')
            continue
        if r.answer_text is None:
            body.append('<p class="muted">Not answered.</p>')
            continue
        body.append(f"<p><b>Your answer:</b> {esc(r.answer_text)}</p>")
        if r.status is ResponseStatus.EVALUATION_FAILED:
            body.append(
                '<p class="muted">Evaluation pending (the AI evaluator was unavailable).</p>'
            )
            continue
        scores = ", ".join(
            f"{_CRITERIA_LABELS.get(k, k)} {v}"
            for k, v in r.criterion_scores.items()
            if v is not None
        )
        body.append(f'<p class="muted">Score {esc(r.overall_score)} / 10 · {esc(scores)}</p>')
        if r.feedback:
            body.append(f"<p>{esc(r.feedback)}</p>")
        if r.strengths:
            body.append("<p><b>Strengths</b></p>" + bullets(r.strengths))
        if r.weaknesses:
            body.append("<p><b>To improve</b></p>" + bullets([*r.weaknesses, *r.improvements]))
        if r.example_answer:
            body.append(f"<p><b>Example of a stronger answer:</b> {esc(r.example_answer)}</p>")
    return render_pdf("Mock interview report", "".join(body), subtitle=s.target_role)
