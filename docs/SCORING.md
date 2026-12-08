# Scoring methodology

**Versions:** scoring `s1.0.0` and taxonomy `t1.1.0`.

**Code:**
- [`app/ai/scoring/engine.py`](../backend/app/ai/scoring/engine.py)
- [`app/ai/analysis/`](../backend/app/ai/analysis/)
- [`app/ai/skills/taxonomy.yaml`](../backend/app/ai/skills/taxonomy.yaml)

The overall score is **an estimate of keyword and evidence alignment between one resume and one job description. It is not a hiring decision.** Every report carries this disclaimer.

## Principles

- **Deterministic.** No LLM output is an input to the score.
  - The same inputs under the same configuration (`input_hash`) and the same `SCORING_VERSION` give the same score, to two decimals.
  - A test checks that an LLM-written narrative and the template narrative give the same score.
- **Evidence-based.** Evidence is read from the resume's normalized text, line by line.
  - Every quote is a verbatim substring with character offsets and a page number.
  - The LLM extraction cannot add evidence.
- **Honest about gaps in information.** Requirements a resume cannot prove either way are *unverifiable* and are left out of the denominator. A component that cannot be evaluated has its weight re-normalized across the others, and the breakdown says why.
- **Versioned.** Any change to the weights, formulas or taxonomy bumps `SCORING_VERSION` or the taxonomy version. Both feed `config_hash`, so old analyses are never silently re-labelled.

## Skill matching

### Taxonomy

The taxonomy has 115 skills. Each entry has:
- a canonical **key** and display **name**;
- **aliases**, matched as whole terms (`postgres` → PostgreSQL, `k8s` → Kubernetes);
- a **family**, whose siblings are partial substitutes (PostgreSQL ~ MySQL);
- **implies**, which is transitive. PostgreSQL work shows SQL, and Next.js → React → JavaScript.
- **case_sensitive**, for short names that are also ordinary words (Go, C, R).

Aliases that are too ambiguous to match safely were left out. Examples: "rest", "ts", "ci", "logging", "jwt".

### Requirement grouping

Each skill-type JD requirement (required skill, preferred skill, tool, soft skill) is split into the taxonomy skills it names.
- **Alternatives:** "FastAPI or Django", "Java / Kotlin" and "Spark, or similar Flink" form one group, and the best option in the group counts.
- **Separate skills:** "Python and FastAPI" yields two requirements.
- **A slash inside a skill name** ("CI/CD") is not an alternative.
- **Each skill is scored once,** under its strongest category: required, then preferred, then tool, then soft.
- **Tool rows** that repeat a skill already named are dropped. Tools the JD doesn't classify count as preferred.
- **Requirements naming no taxonomy skill:**
  - short terms (up to 3 words) are searched for literally;
  - longer sentences are unverifiable unless a related passage is found semantically.

### Match status

| Status | Rule | Credit |
|---|---|---|
| **matched** | The skill (or a skill implying it) appears in a *demonstrated* section: experience, projects, certifications, achievements | 1 |
| **partial** | Listed only (skills, summary, coursework); **or** a family sibling appears; **or** vector retrieval found related work in a demonstrated section with similarity ≥ `ANALYSIS_SEMANTIC_MIN_SIMILARITY` | 0.5 |
| **missing** | None of the above | 0 |
| **unverifiable** | Soft skills ("communication", "ownership") and conditions a resume can't show | excluded |

`ANALYSIS_SEMANTIC_MIN_SIMILARITY` defaults to 0.5. It is model-specific, so tune it for real embeddings with the RAG eval set.

## Components

Each component scores from 0 to 1.

| Component | Weight | Computation |
|---|---|---|
| Required skills | 40 | (matched + 0.5 × partial) / evaluable required skills |
| Preferred skills | 10 | the same, over preferred skills and tools |
| Experience | 20 | weighted: **years** 0.5 (`min(1, years counted / years required)`), **seniority** 0.2 (1 − 0.35 per level short), **relevance** 0.3 (share of required skills shown in experience). Parts that don't apply are dropped and the rest re-weighted. With no years or level requirement, relevance alone. |
| Projects | 15 | 0.7 × share of required skills shown in projects + 0.3 × min(1, detailed projects / 2) |
| Education | 10 | level fit (1 if the degree level is met, 0.5 if one level below) × (0.7 + 0.3 × field fit). Field fit is 1 for a field match, 0.75 for a related field when the JD accepts related fields, otherwise 0 to 0.25. **Not evaluable** if the JD states no education requirement. |
| ATS readability | 5 | share of 9 checks passed: email, phone, experience or projects heading, education heading, skills heading, 200 to 1,200 words, at most 2 pages, text (not scanned) PDF, at least 3 bullet points |

**Experience details:**
- Years come from the dated roles in the resume's structured extraction.
- Overlapping roles are merged, so the same months aren't counted twice.
- Internships, trainee and TA roles count half toward the years requirement.
- Roles that start in the future are ignored.
- The seniority levels are intern < 0.5 years, entry < 2.5, mid < 5.5, senior < 9, and lead above that.

**Projects:** the LLM project-relevance rubric from the original design was **dropped**. Keeping the projects component deterministic removed the only model-dependent input to the score.

## Overall score and confidence

```
overall = Σ (effective_weight × component score)        over evaluable components
effective_weight = 100 × weight / Σ weights of evaluable components
```

For example, with no education requirement the other weights are scaled up to fill 100, so the required-skills weight becomes 40 / 90 × 100 = 44.4.

Confidence starts at **high**, and each of these lowers it by one step:
- fewer than 3 checkable required skills, or none (none lowers it by two steps);
- at least as many unverifiable required items as checkable ones;
- 3 or more components not evaluable;
- an optional step degraded (retrieval, explanations);
- more than 25% of the structured extraction failed verification against the resume text.

One step down is **medium**; two or more is **low**. The reasons are stored in `score_breakdown.confidence_reasons`.

## Gaps and recommendations

| Gap | When | Priority |
|---|---|---|
| `missing_required` | A required skill is missing | high |
| `missing_preferred` | A preferred skill is missing | medium |
| `needs_evidence` | Partial because it is listed only | medium (required) or low |
| `partial` | Partial through a family sibling or semantic match | medium (required) or low |

Gaps are deduplicated by skill, keeping the highest priority, and ordered by priority, then JD order. This order is the `roadmap_order`.

Recommendations are generated from:
- the gaps;
- weak components (experience below 0.5, education below 0.7);
- failed ATS checks.

Every recommendation says to describe only work the user actually did.

## What is stored

`analyses.score_breakdown` (JSONB) holds:
- `components` (score, weight, effective weight, details, note);
- `weights`, `scoring_version`, `taxonomy_version`;
- `confidence_reasons`, `ats_checks`;
- `narrative` (source `llm` or `template`, model, prompt version);
- `evidence_dropped`;
- the `disclaimer`.

Per-skill rows are in `skill_matches`, with their evidence. Gaps and recommendations are in `skill_gaps` and `recommendations`.
