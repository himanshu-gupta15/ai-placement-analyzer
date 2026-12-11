"""Model -> response conversions and report rendering for analyses."""

from __future__ import annotations

import json
from typing import Any

from app.models import Analysis
from app.schemas.analyses import (
    AnalysisDetailResponse,
    AnalysisDocuments,
    AnalysisListItem,
    AnalysisSummary,
    ComparedComponent,
    ComparedSkill,
    CompareResponse,
    EvidenceResponse,
    RecommendationResponse,
    Reproducibility,
    SkillGapResponse,
    SkillMatchResponse,
)
from app.services.analyses import AnalysisDetail, AnalysisListEntry


def analysis_summary(analysis: Analysis, *, reused: bool = False) -> AnalysisSummary:
    return AnalysisSummary(
        id=analysis.id,
        status=analysis.status,
        progress_step=analysis.progress_step,
        resume_version_id=analysis.resume_version_id,
        job_description_id=analysis.job_description_id,
        overall_score=float(analysis.overall_score) if analysis.overall_score is not None else None,
        confidence=analysis.confidence,
        degraded_steps=list(analysis.degraded_steps or []),
        error_code=analysis.error_code,
        error_message=analysis.error_message_safe,
        created_at=analysis.created_at,
        completed_at=analysis.completed_at,
        reused=reused,
    )


def analysis_list_item(entry: AnalysisListEntry) -> AnalysisListItem:
    names = entry.documents
    return AnalysisListItem(
        **analysis_summary(entry.analysis).model_dump(),
        documents=AnalysisDocuments(
            resume_title=names.resume_title,
            resume_version_number=names.resume_version_number,
            job_title=names.job_title,
            company_name=names.company_name,
        ),
    )


def _documents(detail: AnalysisDetail) -> AnalysisDocuments:
    return AnalysisDocuments(
        resume_title=detail.resume_title,
        resume_version_number=detail.resume_version_number,
        job_title=detail.job_title,
        company_name=detail.company_name,
    )


def analysis_detail(detail: AnalysisDetail) -> AnalysisDetailResponse:
    a = detail.analysis
    return AnalysisDetailResponse(
        **analysis_summary(a).model_dump(),
        summary=a.summary,
        score_breakdown=dict(a.score_breakdown or {}),
        documents=_documents(detail),
        skills=[
            SkillMatchResponse(
                id=m.id,
                job_requirement_id=m.job_requirement_id,
                skill=m.skill,
                requirement_type=m.requirement_type,
                status=m.match_status,
                method=m.match_method,
                explanation=m.explanation,
                similarity=m.similarity,
                evidence=[EvidenceResponse.model_validate(e) for e in m.evidence],
            )
            for m in detail.matches
        ],
        gaps=[
            SkillGapResponse(
                skill=g.skill,
                gap_type=g.gap_type,
                priority=g.priority,
                why_it_matters=g.why_it_matters,
                roadmap_order=g.roadmap_order,
            )
            for g in detail.gaps
        ],
        recommendations=[
            RecommendationResponse(
                category=r.category,
                priority=r.priority,
                title=r.title,
                detail=r.detail,
                related_skill=r.related_skill,
            )
            for r in detail.recommendations
        ],
        reproducibility=Reproducibility(
            llm_provider=a.llm_provider,
            llm_model=a.llm_model,
            embedding_provider=a.embedding_provider,
            embedding_model=a.embedding_model,
            embedding_dim=a.embedding_dim,
            prompt_version=a.prompt_version,
            scoring_version=a.scoring_version,
            config_hash=a.config_hash,
            input_hash=a.input_hash,
        ),
    )


def compare_response(details: list[AnalysisDetail]) -> CompareResponse:
    components: dict[str, ComparedComponent] = {}
    for index, detail in enumerate(details):
        for c in (detail.analysis.score_breakdown or {}).get("components", []):
            entry = components.setdefault(
                c["key"],
                ComparedComponent(key=c["key"], label=c["label"], scores=[None] * len(details)),
            )
            if c.get("evaluable") and c.get("score") is not None:
                entry.scores[index] = round(100 * float(c["score"]), 2)
    skills: dict[tuple[str, str], ComparedSkill] = {}
    for index, detail in enumerate(details):
        for m in detail.matches:
            key = (m.skill.casefold(), m.requirement_type.value)
            entry_skill = skills.setdefault(
                key,
                ComparedSkill(
                    skill=m.skill,
                    requirement_type=m.requirement_type,
                    statuses=[None] * len(details),
                ),
            )
            entry_skill.statuses[index] = m.match_status
    return CompareResponse(
        analyses=[analysis_summary(d.analysis) for d in details],
        documents=[_documents(d) for d in details],
        components=list(components.values()),
        skills=list(skills.values()),
    )


# ----------------------------------------------------------------------------- reports


def report_json(detail: AnalysisDetail) -> bytes:
    return json.dumps(
        analysis_detail(detail).model_dump(mode="json"), indent=2, ensure_ascii=False
    ).encode("utf-8")


def _md(text: Any) -> str:
    """Escape Markdown control characters in untrusted text (resume quotes, titles)."""
    value = " ".join(str(text).split())
    for ch in "\\`*_{}[]<>()#+!|":
        value = value.replace(ch, "\\" + ch)
    return value


def report_markdown(detail: AnalysisDetail) -> bytes:
    a = detail.analysis
    breakdown = a.score_breakdown or {}
    narrative = breakdown.get("narrative") or {}
    lines = [
        "# Resume analysis report",
        "",
        f"- **Resume:** {_md(detail.resume_title or '-')} (version {detail.resume_version_number})",
        f"- **Job:** {_md(detail.job_title or '-')}"
        + (f" at {_md(detail.company_name)}" if detail.company_name else ""),
        f"- **Date:** {(a.completed_at or a.created_at).date().isoformat()}",
        f"- **Overall alignment:** {a.overall_score} / 100 (confidence: {a.confidence})",
        "",
        f"> {_md(breakdown.get('disclaimer', ''))}",
        "",
        "## Summary",
        "",
        _md(a.summary or ""),
        "",
        "## Score breakdown",
        "",
        "| Component | Weight | Score |",
        "|---|---|---|",
    ]
    for c in breakdown.get("components", []):
        score = f"{100 * float(c['score']):.0f}" if c.get("evaluable") else "not assessed"
        lines.append(f"| {_md(c['label'])} | {c.get('effective_weight', 0):.1f} | {score} |")
    lines += ["", "## Skills", "", "| Skill | Type | Status | Evidence |", "|---|---|---|---|"]
    for m in detail.matches:
        quote = m.evidence[0]["quote"] if m.evidence else ""
        lines.append(
            f"| {_md(m.skill)} | {m.requirement_type.value} | {m.match_status.value} | "
            f"{_md(quote[:120])} |"
        )
    if narrative.get("strengths"):
        lines += ["", "## Strengths", ""]
        lines += [f"- {_md(s['point'])}" for s in narrative["strengths"]]
    if detail.gaps:
        lines += ["", "## Gaps", ""]
        lines += [
            f"- **{_md(g.skill)}** ({g.priority.value}): {_md(g.why_it_matters or '')}"
            for g in detail.gaps
        ]
    if detail.recommendations:
        lines += ["", "## Recommendations", ""]
        lines += [f"- **{_md(r.title)}:** {_md(r.detail)}" for r in detail.recommendations]
    lines += [
        "",
        "---",
        f"Scoring {a.scoring_version}, prompts {a.prompt_version}, "
        f"embeddings {a.embedding_provider}/{a.embedding_model}. "
        f"Explanations: {narrative.get('source', 'template')}.",
        "",
    ]
    return "\n".join(lines).encode("utf-8")
