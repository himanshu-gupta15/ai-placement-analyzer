"""Profile assessors, the deterministic scoring engine, gaps and narrative validation."""

from __future__ import annotations

from datetime import date

import pytest

from app.ai.analysis.gaps import find_gaps, recommendations
from app.ai.analysis.narrative import (
    AnalysisNarrative,
    ImprovementPoint,
    StrengthPoint,
    build_facts,
    template_narrative,
    validate_narrative,
)
from app.ai.analysis.profile import (
    assess_ats,
    assess_education,
    assess_experience,
    ats_checks,
    experience_years,
    parse_month,
    roles_from,
)
from app.ai.analysis.types import ComponentResult, SkillResult
from app.ai.scoring.engine import DEFAULT_WEIGHTS, combine, skill_component
from app.models.enums import (
    Confidence,
    ExperienceLevel,
    GapType,
    MatchMethod,
    MatchStatus,
    Priority,
    RequirementType,
    SectionType,
)
from tests.unit.analysis_helpers import req, resume

TODAY = date(2026, 12, 8)


def skill(
    name: str,
    status: MatchStatus,
    rtype: RequirementType = RequirementType.REQUIRED,
    method: MatchMethod = MatchMethod.EXACT,
) -> SkillResult:
    return SkillResult(
        requirement_id=None,
        requirement_text=name,
        skill=name,
        skill_key=name.casefold(),
        requirement_type=rtype,
        status=status,
        method=method,
        reason="test",
    )


# ----------------------------------------------------------------------------- dates & experience


@pytest.mark.parametrize(
    ("value", "end", "expected"),
    [
        ("May 2024", False, date(2024, 5, 1)),
        ("05/2024", False, date(2024, 5, 1)),
        ("2023", False, date(2023, 1, 1)),
        ("2023", True, date(2023, 12, 1)),
        ("Present", True, date(2026, 12, 1)),
        ("", False, None),
        ("sometime", False, None),
    ],
)
def test_parse_month(value: str, end: bool, expected: date | None) -> None:
    assert parse_month(value, today=TODAY, end=end) == expected


def test_overlapping_roles_count_once_and_internships_are_separate() -> None:
    parsed = {
        "experience": [
            {"title": "Engineer", "start_date": "Jan 2022", "end_date": "Dec 2023"},
            {"title": "Engineer (side)", "start_date": "Jun 2023", "end_date": "Dec 2023"},
            {"title": "Software Intern", "start_date": "Jan 2021", "end_date": "Jun 2021"},
            {"title": "Future", "start_date": "Jan 2030", "end_date": "Present"},
        ]
    }
    roles = roles_from(parsed, TODAY)
    assert len(roles) == 3  # the future role is ignored
    total, full_time = experience_years(roles)
    assert full_time == 2.0
    assert total == 2.5


def test_experience_meets_years_requirement() -> None:
    parsed = {"experience": [{"title": "Engineer", "start_date": "Jan 2020", "is_current": True}]}
    result = assess_experience(
        parsed, [req("3+ years", "experience", min_years=3)], ExperienceLevel.MID, [], TODAY
    )
    assert result.evaluable
    assert result.details["years_fit"] == 1.0
    assert result.details["seniority_fit"] == 1.0


def test_experience_short_of_requirement_scores_proportionally() -> None:
    parsed = {
        "experience": [{"title": "Engineer", "start_date": "Jan 2025", "end_date": "Dec 2025"}]
    }
    result = assess_experience(
        parsed, [req("4 years", "experience", min_years=4)], ExperienceLevel.SENIOR, [], TODAY
    )
    assert result.details["years_fit"] == 0.25
    assert result.details["seniority_fit"] is not None and result.details["seniority_fit"] < 1
    assert result.score is not None and result.score < 0.5


def test_experience_without_any_requirement_or_evidence_is_not_evaluable() -> None:
    result = assess_experience({}, [], None, [], TODAY)
    assert not result.evaluable
    assert result.note


# ----------------------------------------------------------------------------- education


def test_education_level_and_field() -> None:
    asks = [req("Bachelor's degree in Computer Science or related field", "education")]
    cs = assess_education(
        {"education": [{"degree": "B.Tech", "field_of_study": "Computer Science"}]}, asks
    )
    other = assess_education(
        {"education": [{"degree": "B.Sc", "field_of_study": "Electronics"}]}, asks
    )
    none = assess_education({"education": []}, asks)
    assert cs.score == 1.0
    assert none.score == 0.0
    assert other.score is not None and 0 < other.score < 1


def test_education_without_requirement_is_not_evaluable() -> None:
    assert not assess_education({}, []).evaluable


# ----------------------------------------------------------------------------- ATS


def test_ats_checks_report_failures_with_tips() -> None:
    ev = resume([(SectionType.SKILLS, ["Python"])])
    checks = {c.key: c for c in ats_checks(ev.text, ev, 3, {})}
    assert not checks["email"].passed
    assert not checks["experience_or_projects"].passed
    assert not checks["pages"].passed
    assert checks["skills"].passed
    assert all(c.tip for c in checks.values())
    component = assess_ats(list(checks.values()))
    assert component.score is not None and 0 < component.score < 1


# ----------------------------------------------------------------------------- scoring


def test_skill_component_partial_counts_half_and_unverifiable_is_excluded() -> None:
    skills = [
        skill("A", MatchStatus.MATCHED),
        skill("B", MatchStatus.PARTIAL),
        skill("C", MatchStatus.MISSING),
        skill("D", MatchStatus.UNVERIFIABLE),
        skill("E", MatchStatus.MATCHED, RequirementType.PREFERRED),
    ]
    component = skill_component("required_skills", "Required", skills, RequirementType.REQUIRED)
    assert component.score == 0.5  # (1 + 0.5) / 3
    assert component.details["evaluable"] == 3


def _component(key: str, score: float | None) -> ComponentResult:
    return ComponentResult(
        key=key,
        label=key,
        weight=0,
        evaluable=score is not None,
        score=score,
        details={"evaluable": 5} if key == "required_skills" else {},
    )


def _all(**scores: float | None) -> list[ComponentResult]:
    keys = ["required_skills", "preferred_skills", "experience", "projects", "education", "ats"]
    return [_component(k, scores.get(k, 1.0)) for k in keys]


def test_golden_overall_score() -> None:
    result = combine(
        _all(
            required_skills=0.75,
            preferred_skills=0.5,
            experience=0.6,
            projects=0.4,
            education=1.0,
            ats=0.8,
        ),
        weights=DEFAULT_WEIGHTS,
        version="s1.0.0",
        degraded_steps=[],
        extraction_dropped_share=0.0,
    )
    # 40*.75 + 10*.5 + 20*.6 + 15*.4 + 10*1 + 5*.8 = 30 + 5 + 12 + 6 + 10 + 4
    assert result.overall == 67.0
    assert result.confidence is Confidence.HIGH
    assert sum(c.effective_weight for c in result.components) == pytest.approx(100)


def test_unevaluable_components_are_renormalized() -> None:
    result = combine(
        _all(education=None, preferred_skills=None),
        weights=DEFAULT_WEIGHTS,
        version="s1.0.0",
        degraded_steps=[],
        extraction_dropped_share=0.0,
    )
    assert result.overall == 100.0
    weights = {c.key: c.effective_weight for c in result.components}
    assert weights["education"] == 0 and weights["preferred_skills"] == 0
    assert weights["required_skills"] == pytest.approx(50.0)  # 40 / 80


def test_scoring_is_reproducible() -> None:
    args = {
        "weights": DEFAULT_WEIGHTS,
        "version": "s1.0.0",
        "degraded_steps": [],
        "extraction_dropped_share": 0.0,
    }
    first = combine(_all(required_skills=0.3333, ats=0.7778), **args)  # type: ignore[arg-type]
    second = combine(_all(required_skills=0.3333, ats=0.7778), **args)  # type: ignore[arg-type]
    assert first == second


def test_confidence_drops_with_degraded_steps_and_missing_requirements() -> None:
    base = {"weights": DEFAULT_WEIGHTS, "version": "s1.0.0"}
    degraded = combine(
        _all(),
        degraded_steps=["embeddings"],
        extraction_dropped_share=0.0,
        **base,  # type: ignore[arg-type]
    )
    no_required = combine(
        _all(required_skills=None, education=None, preferred_skills=None),
        degraded_steps=["embeddings"],
        extraction_dropped_share=0.5,
        **base,  # type: ignore[arg-type]
    )
    assert degraded.confidence is Confidence.MEDIUM
    assert no_required.confidence is Confidence.LOW
    assert no_required.confidence_reasons


# ----------------------------------------------------------------------------- gaps


def test_gaps_are_prioritized_and_deduplicated() -> None:
    gaps = find_gaps(
        [
            skill("Docker", MatchStatus.PARTIAL),
            skill("Kafka", MatchStatus.MISSING, RequirementType.PREFERRED),
            skill("Kubernetes", MatchStatus.MISSING),
            skill("Kubernetes", MatchStatus.MISSING, RequirementType.PREFERRED),
            skill("Python", MatchStatus.MATCHED),
        ]
    )
    assert [(g.skill, g.priority, g.gap_type) for g in gaps] == [
        ("Kubernetes", Priority.HIGH, GapType.MISSING_REQUIRED),
        ("Docker", Priority.MEDIUM, GapType.NEEDS_EVIDENCE),
        ("Kafka", Priority.MEDIUM, GapType.MISSING_PREFERRED),
    ]
    assert [g.roadmap_order for g in gaps] == [0, 1, 2]
    recs = recommendations(gaps, [], [])
    assert {r.related_skill for r in recs} >= {"Kubernetes", "Docker"}


# ----------------------------------------------------------------------------- narrative


def _narrative_inputs() -> tuple[list[SkillResult], list[object]]:
    skills = [skill("Python", MatchStatus.MATCHED), skill("Kubernetes", MatchStatus.MISSING)]
    return skills, list(find_gaps(skills))


@pytest.mark.parametrize(
    "summary",
    [
        "You are a 92% match for this role.",
        "Your score is excellent.",
        "This resume rates 8/10 points overall: 85 out of 100.",
        "You will get hired for this job.",
    ],
)
def test_narrative_with_score_or_hiring_claims_is_rejected(summary: str) -> None:
    ev = resume([(SectionType.EXPERIENCE, ["Built APIs in Python"])])
    skills, gaps = _narrative_inputs()
    checked = validate_narrative(AnalysisNarrative(summary=summary), ev, skills, gaps)  # type: ignore[arg-type]
    assert checked.problems


def test_narrative_strengths_must_quote_the_resume() -> None:
    ev = resume([(SectionType.EXPERIENCE, ["Built APIs in Python"])])
    skills, gaps = _narrative_inputs()
    narrative = AnalysisNarrative(
        summary="Strong Python background; Kubernetes is the main gap.",
        strengths=[
            StrengthPoint(point="Python APIs", evidence_quote="Built APIs in Python"),
            StrengthPoint(point="Led 40 engineers", evidence_quote="Managed a team of 40"),
        ],
        improvements=[
            ImprovementPoint(point="Learn Kubernetes", related_skill="Kubernetes"),
            ImprovementPoint(point="Python", related_skill="Python"),
        ],
    )
    checked = validate_narrative(narrative, ev, skills, gaps)  # type: ignore[arg-type]
    assert checked.problems == []
    assert checked.dropped_strengths == 1
    assert [s.point for s in checked.narrative.strengths] == ["Python APIs"]
    # A matched skill can't be named as an improvement area.
    assert [i.related_skill for i in checked.narrative.improvements] == ["Kubernetes", None]


def test_narrative_with_only_invented_strengths_is_rejected() -> None:
    ev = resume([(SectionType.EXPERIENCE, ["Built APIs in Python"])])
    skills, gaps = _narrative_inputs()
    narrative = AnalysisNarrative(
        summary="Good fit.",
        strengths=[StrengthPoint(point="x", evidence_quote="Invented quote")],
    )
    assert validate_narrative(narrative, ev, skills, gaps).problems  # type: ignore[arg-type]


def test_facts_for_the_llm_contain_no_score_numbers() -> None:
    skills, gaps = _narrative_inputs()
    score = combine(
        _all(required_skills=0.5),
        weights=DEFAULT_WEIGHTS,
        version="s1.0.0",
        degraded_steps=[],
        extraction_dropped_share=0.0,
    )
    facts = build_facts(skills, gaps, score)  # type: ignore[arg-type]
    assert str(score.overall) not in facts
    assert "overall" not in facts


def test_template_narrative_passes_its_own_validation() -> None:
    ev = resume([(SectionType.EXPERIENCE, ["Built APIs in Python"])])
    python = skill("Python", MatchStatus.MATCHED).model_copy(
        update={"evidence": ev.for_skill("python")}
    )
    skills = [python, skill("Kubernetes", MatchStatus.MISSING)]
    gaps = find_gaps(skills)
    narrative = template_narrative(skills, gaps, "Backend Engineer")
    assert "1 of the 2" in narrative.summary
    checked = validate_narrative(narrative, ev, skills, gaps)
    assert checked.problems == [] and checked.dropped_strengths == 0
