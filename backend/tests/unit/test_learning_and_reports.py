"""Roadmap planner, interview summary aggregation and PDF rendering."""

from __future__ import annotations

import uuid
from typing import Any

import pymupdf
import pytest

from app.ai.learning.roadmap import (
    GapInput,
    get_catalog,
    levels_for,
    plan_roadmap,
    resources_for,
    track_for,
)
from app.core.errors import ErrorCode
from app.models import InterviewResponse
from app.models.enums import (
    GapType,
    GenerationSource,
    MilestoneLevel,
    Priority,
    QuestionCategory,
    ResponseKind,
    ResponseStatus,
)
from app.reports import pdf as pdf_module
from app.reports.pdf import ReportError, esc, render_pdf
from app.services.interviews import questions_for_duration, summarize

_pdf: Any = pymupdf


def _gap(skill: str, key: str | None, gap_type: GapType, priority: Priority) -> GapInput:
    return GapInput(
        skill=skill,
        skill_key=key,
        gap_type=gap_type,
        priority=priority,
        why=f"{skill} is listed in the job description.",
        requirement_texts=(f"Experience with {skill}",),
    )


# ----------------------------------------------------------------------------- roadmap planner


def test_empty_gaps_give_empty_plan() -> None:
    assert plan_roadmap([], role="Backend Engineer", candidate_level="entry") == []


def test_plan_groups_by_level_then_priority() -> None:
    plans = plan_roadmap(
        [
            _gap("Kubernetes", "kubernetes", GapType.MISSING_PREFERRED, Priority.MEDIUM),
            _gap("Python", "python", GapType.MISSING_REQUIRED, Priority.HIGH),
        ],
        role="Backend Engineer",
        candidate_level="entry",
    )
    order = {MilestoneLevel.BEGINNER: 0, MilestoneLevel.INTERMEDIATE: 1, MilestoneLevel.ADVANCED: 2}
    keys = [(order[p.level], 0 if p.priority is Priority.HIGH else 1) for p in plans]
    assert keys == sorted(keys)
    assert len(plans) == 3 + 2  # required: 3 levels, preferred: 2
    for p in plans:
        assert p.objectives and p.exercises and p.project and p.reason
        assert 1 <= p.estimated_hours <= 500
        assert "{" not in p.title + p.project + " ".join(p.objectives)
        assert 'Job description: "Experience with' in p.reason


def test_levels_by_gap_type() -> None:
    b, i, a = MilestoneLevel.BEGINNER, MilestoneLevel.INTERMEDIATE, MilestoneLevel.ADVANCED
    assert levels_for(GapType.MISSING_REQUIRED, Priority.HIGH) == [b, i, a]
    assert levels_for(GapType.MISSING_PREFERRED, Priority.LOW) == [b, i]
    assert levels_for(GapType.NEEDS_EVIDENCE, Priority.HIGH) == [i, a]
    assert levels_for(GapType.NEEDS_EVIDENCE, Priority.LOW) == [i]
    assert levels_for(GapType.PARTIAL, Priority.MEDIUM) == [b, i]


def test_resources_are_official_docs_or_labelled_suggestions() -> None:
    docs = resources_for("Python", "python")
    assert docs[0]["kind"] == "official_documentation"
    assert docs[0]["url"].startswith("https://")
    assert docs[0]["checked_on"] == get_catalog().docs_checked_on
    unknown = resources_for("Obscure Tool", None)
    assert unknown[0]["kind"] == "search_suggestion" and unknown[0]["url"] is None


def test_every_catalog_doc_link_is_https() -> None:
    for key, doc in get_catalog().docs.items():
        assert doc["url"].startswith("https://"), key


def test_every_track_has_all_levels() -> None:
    catalog = get_catalog()
    for track, levels in catalog.tracks.items():
        assert set(levels) == {"beginner", "intermediate", "advanced"}, track
    assert track_for(None) == "general"
    assert track_for("python") in catalog.tracks


def test_needs_evidence_cites_the_resume() -> None:
    gap = GapInput(
        skill="Docker",
        skill_key="docker",
        gap_type=GapType.NEEDS_EVIDENCE,
        priority=Priority.HIGH,
        why="x",
        evidence_quote="Skills: Docker, Git",
        evidence_section="skills",
    )
    plans = plan_roadmap([gap], role=None, candidate_level=None)
    assert all("Skills: Docker, Git" in p.current_evidence for p in plans)


# ----------------------------------------------------------------------------- summary


def _response(status: ResponseStatus, score: float | None = None, **kw: Any) -> InterviewResponse:
    criteria = (
        {
            "technical_correctness": int(score),
            "problem_solving": int(score),
            "communication": 8,
            "completeness": int(score),
            "relevance": 9,
            "practical_understanding": int(score),
        }
        if score is not None
        else {}
    )
    return InterviewResponse(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        question_text="q",
        order_index=0,
        kind=kw.get("kind", ResponseKind.QUESTION),
        status=status,
        category=kw.get("category", QuestionCategory.SQL),
        criterion_scores=criteria,
        overall_score=score,
        missing_concepts=kw.get("missing", []),
        evaluation_source=GenerationSource.TEMPLATE if score is not None else None,
    )


def test_summary_never_scores_unanswered_questions() -> None:
    responses = [
        _response(ResponseStatus.EVALUATED, 6.0, missing=["joins"]),
        _response(ResponseStatus.EVALUATED, 8.0, missing=["joins", "indexes"]),
        _response(ResponseStatus.SKIPPED),
        _response(ResponseStatus.EVALUATION_FAILED),
        _response(ResponseStatus.PENDING),
    ]
    s = summarize(responses)
    assert s["asked"] == 5 and s["evaluated"] == 2
    assert s["skipped"] == 1 and s["unevaluated"] == 1
    assert s["overall"] == 7.0
    assert s["criteria"]["communication"] == 8.0
    assert s["frequently_missed_concepts"][0] == "joins"
    assert s["by_category"] == {"sql": 7.0}
    assert s["disclaimer"]


def test_summary_of_nothing_answered_has_no_score() -> None:
    s = summarize([_response(ResponseStatus.SKIPPED)])
    assert s["overall"] is None
    assert all(v is None for v in s["criteria"].values())


@pytest.mark.parametrize(("minutes", "count"), [(5, 2), (30, 5), (60, 10), (120, 12)])
def test_questions_for_duration(minutes: int, count: int) -> None:
    assert questions_for_duration(minutes) == count


# ----------------------------------------------------------------------------- PDF


def _text(data: bytes) -> tuple[int, str]:
    doc = _pdf.open(stream=data, filetype="pdf")
    try:
        return doc.page_count, "".join(page.get_text() for page in doc)
    finally:
        doc.close()


def test_render_pdf_paginates_and_numbers_pages() -> None:
    body = "".join(
        f"<h2>Section {i}</h2><p>{'Lorem ipsum dolor sit amet. ' * 40}</p>" for i in range(12)
    )
    data = render_pdf("Test report", body, subtitle="Subtitle")
    assert data.startswith(b"%PDF")
    pages, text = _text(data)
    assert pages > 1
    assert f"page 1 of {pages}" in text and f"page {pages} of {pages}" in text
    assert "Test report" in text


def test_user_text_is_escaped_not_rendered_as_markup() -> None:
    hostile = '<script>alert(1)</script><a href="file:///etc/passwd">x</a>'
    data = render_pdf("Escaping", f"<p>{esc(hostile)}</p>")
    _, text = _text(data)
    assert "<script>alert(1)</script>" in text  # shown literally, never interpreted


def test_render_failure_becomes_safe_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("renderer crashed: /secret/path")

    monkeypatch.setattr(pdf_module._pdf, "Story", Broken)
    with pytest.raises(ReportError) as info:
        render_pdf("x", "<p>y</p>")
    assert info.value.code is ErrorCode.REPORT_FAILED
    assert info.value.status_code == 500
    assert "/secret/path" not in str(info.value)
