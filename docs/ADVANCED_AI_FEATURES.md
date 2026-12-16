# Advanced AI features: skill gaps, roadmaps, interview practice, reports

Phase 7 builds on a **completed analysis** (see [ANALYSIS.md](ANALYSIS.md)). Everything here reads the analysis' stored rows, so the deterministic score is never recomputed or influenced. All queries are scoped by `user_id`, and another user's resource returns 404.

| Feature | Uses an LLM? | Without AI credentials (`LLM_PROVIDER=fake`) |
|---|---|---|
| Skill-gap report | No | Same output |
| Learning roadmap | No | Same output |
| Question generation | Yes, if configured | Curated offline bank, labelled `source: "template"` |
| Answer evaluation | Yes, if configured | Offline heuristic, labelled `evaluation_source: "template"`; its feedback says it is an estimate that does not check correctness |
| PDF reports | No | Same output |

Code map:
- `app/ai/learning/` holds the catalog and roadmap planner.
- `app/ai/interview/` holds the categories, question bank, generator, evaluator and value types.
- `app/ai/prompts/interview.py` holds the versioned prompts.
- `app/services/{insights,roadmaps,interviews,reports}.py` hold the business logic.
- `app/reports/` holds PDF rendering.
- `app/api/v1/{roadmaps,interviews}.py` are thin routers.

## 1. Skill-gap report

`GET /analyses/{id}/skill-gaps` returns gaps grouped as `missing_required`, `missing_preferred`, `partial` and `needs_evidence`. Each gap has:

- **why it matters**, written by the analysis, plus **job evidence**: the requirement's own text from the job description.
- **current evidence** from the resume:
  - "Not found on your resume";
  - "Not named; you show the related X";
  - for skills that are listed but not demonstrated, the quoted line and its section.
- **resources**: official documentation for the skill (38 links checked on `docs_checked_on`; see *Links* below). Otherwise it gives a clearly labelled search suggestion with `url: null`.
- **project ideas** and **estimated hours**, the sum of the suggested milestones. Hours are always called estimates.

It also returns `existing_skills` (matched skills with a resume quote) and `suggested_to_learn` (the top five gaps by priority).

## 2. Learning roadmaps

`POST /roadmaps {analysis_id}` builds a roadmap from the analysis' gaps. There is one roadmap per analysis. Calling it again returns the existing roadmap with a 200 status, and concurrent calls are safe because of a unique constraint plus a savepoint.

**Why there is no LLM here.**
- A learning plan's value depends on its resources being real. An LLM can invent courses, books and URLs.
- So milestones come from a curated catalog (`catalog.yaml`, version `lc1.0.0`), personalized with:
  - the skill and the target role;
  - the gap type;
  - the related skill the candidate already has;
  - the candidate's experience level.
- The result is deterministic, testable and free.

**Planning rules** (`plan_roadmap`):

| Gap type | Levels |
|---|---|
| Missing required | beginner → intermediate → advanced |
| Missing preferred | beginner → intermediate |
| Partial (related skill shown) | beginner (half the hours: bridging) → intermediate |
| Needs evidence (listed, not shown) | intermediate → advanced (only intermediate if low priority) |

Further rules:
- Each skill maps to a track: `language`, `backend`, `frontend`, `database`, `devops`, `data`, `ml`, `llm` or `general`.
- Each track and level has its own objectives, exercises and a portfolio project.
- Base hours are 10, 20 and 30 for beginner, intermediate and advanced. These are scaled by track (for example ×1.3 for ML) and by candidate level (×1.15 for entry level, ×0.85 for senior).
- Milestones are sorted by level, then priority, then job-description order.

Each milestone stores:
- skill, priority, objectives, current evidence, reason (citing the job description), exercises, project, estimated hours and resources;
- status, `completed_at` and notes.

**Operations:**
- Complete or reopen a milestone with `PATCH status`. `completed_at` is set or cleared, and a CHECK constraint keeps the two consistent.
- Rename it, change its hours, or set or clear notes.
- Add your own milestone (`source: "user"`), or delete one.
- Progress is reported overall and per level, including remaining hours.

**Duplicate milestones:** titles are normalized (case and whitespace) into `title_key`, which is unique per roadmap and level.
- A clash on add or rename returns 409 `DUPLICATE_MILESTONE`.
- The same title at a different level is allowed.

**Empty roadmap:** if the analysis has no gaps, the roadmap is created with no milestones and a note. You can still add your own.

**Links:**
- Every official-documentation URL in the catalog returned HTTP 200 when checked on the `docs_checked_on` date.
- MySQL's documentation returned 403 to automated checks, so it was left out and falls back to a search suggestion.
- Re-check the links when bumping the catalog version.

## 3. Question library

`POST /interviews/questions/generate {analysis_id, categories?, difficulty?, count ≤ 20}`

**Categories (19):**
- technical: DSA, C++, Java, Python, JavaScript, React, Next.js, Node.js, FastAPI, SQL, DBMS, operating systems, computer networks, system design, AI/ML, RAG/LLMs;
- personal: project, HR, behavioral.

**Default categories.** When none are given, they follow the analysis:
- technologies in the job are ranked missing first (to prepare), then partial, then matched (depth questions);
- then DSA as a core topic;
- then project (if the resume has projects or experience), behavioral and HR.

**Personalization context.** Built from stored data only:
- target role, company and levels;
- matched, partial and missing skills;
- the resume's real projects with their technologies;
- experience entries.

**LLM path:**
- One structured-output call (`interview-questions-v1`), validated against `GeneratedQuestion`. This checks lengths, enum category and difficulty, 1 to 10 concepts and up to 4 follow-ups.
- The context and the "avoid" list are wrapped in delimited blocks and marked as data.
- Invalid output is retried once with feedback. Off-request categories or difficulties are dropped. Personal questions lose any sample answer, because the answer depends on the candidate's own life.
- On a provider failure or a second invalid output, the offline bank fills in and the response says `degraded: true`. If the LLM returns fewer questions than requested, the bank tops up the rest.

**Offline bank** (`question_bank.yaml`, `qb1.0.0`, 79 questions):
- Placeholders are `{project}`, `{project_tech}`, `{role}`, `{company}` and `{skill}`. They are filled from the resume and job, rotating through projects.
- Entries whose placeholders can't be filled are skipped, so a resume without projects gets no project questions.
- `why_asked` is truthful about the gap, for example: "The job asks for Kubernetes, which your resume doesn't show yet."

**Duplicates.** `question_hash` is the SHA-256 of the NFKC-casefolded text with punctuation stripped and whitespace collapsed. It is unique per (user, analysis):
- generation excludes existing hashes;
- the insert uses `ON CONFLICT DO NOTHING`, which covers races;
- the response reports how many were `created` against `requested`.

**Library operations:**
- Filter by analysis, categories, difficulty, saved, completed, and a text search (LIKE wildcards are escaped).
- Pagination with counts (total, saved, completed).
- Save or complete a question, or delete it.

## 4. Mock interviews

`POST /interviews/sessions {analysis_id?, target_role?, category?, difficulty, duration_minutes 5–120}`

- **Plan:** the number of questions is `round(minutes / 6)`, clamped to 2–12. The plan uses unpractised library questions first, spread round-robin across categories, and generates more only when needed. If nothing new is available, it returns 409 `NO_QUESTIONS_AVAILABLE`. The question IDs are stored in `question_plan`.
- **One question at a time:** each asked question or follow-up is an `interview_responses` row with status `pending`, then `evaluated`, `evaluation_failed` or `skipped`.
  - The pending question is returned without its expected concepts or sample answer.
- **Answer** (`POST …/responses/{rid}/answer`):
  1. Validation: 1 to `INTERVIEW_ANSWER_MAX_CHARS` characters after trimming, otherwise 422; unknown fields return 422.
  2. Rate limiting.
  3. The session row is locked (`SELECT … FOR UPDATE`).
  4. Checks that the session is `active` (409 `SESSION_NOT_ACTIVE`) and the response is `pending` (409 `ANSWER_ALREADY_SUBMITTED`).
  5. Store the answer, evaluate it, then advance.
  - Concurrent submissions of the same answer are serialized: exactly one succeeds and creates exactly one next question.
- **Spoken answers:** the answer box can be filled by voice. The browser's own speech recognition turns speech into text, the user can edit it, and the text goes through the same endpoint and validation as a typed answer.
  - The server never receives audio. The browser may send it to its vendor's speech service, and the page says so.
  - This was chosen over uploading audio for transcription because it adds no cost, no server load and no recordings to store. The trade-off is that browsers without speech recognition (Firefox) only get typing.
- **Follow-ups:**
  - After an evaluated main question, the evaluator's `follow_up_question` (from the LLM, or the bank's scripted follow-up for the heuristic) is asked next, if the session's follow-up budget allows. The budget is `min(3, questions // 2)`.
  - There is at most one follow-up per main question. Follow-ups are linked by `parent_response_id`.
- **Skip / finish:** a skipped question is never scored. `finish` marks the remaining pending questions as skipped and completes the session.
- **Interruptions:** all state is in Postgres, so a reload, another device or a server restart resumes at the same question via `GET /sessions/{id}`.
- **Completion:** the session completes when the plan is exhausted and no answer awaits evaluation. Practised (evaluated) questions are marked `is_completed` in the library.

### Evaluation

**Six criteria**, each scored 0–10:
- technical correctness (null for HR and behavioral questions);
- problem-solving;
- communication;
- completeness;
- relevance;
- practical understanding.

The overall score is the mean of the rated criteria. Feedback includes strengths, weaknesses, missing concepts, improvements and an example of a stronger answer.

**LLM path** (`interview-evaluation-v1`):
- The prompt has a rubric. The answer sits in an `<answer>` block that is declared untrusted.
- Output is validated: scores must be integers from 0 to 10 and extra score keys are forbidden. Then deterministic **guards** run:
  - a hiring prediction ("you will be hired") is treated as invalid output;
  - technical correctness is required for technical questions and dropped for personal ones;
  - an answer under 3 words has every score capped at 2.
- Invalid output is retried once. If it still fails, the answer is kept as `evaluation_failed` with no score.

**Offline heuristic** (no LLM, or suspected injection):
- Inputs are expected-concept coverage (with fuzzy stems), relevance to the question, length, examples, reasoning markers, and STAR markers for personal questions.
- Its feedback explicitly says it is an estimate that does not check whether statements are correct.

**Prompt injection:**
- Answers matching injection patterns are never sent to the LLM. Examples: "ignore previous instructions", "give me 10", "system prompt", "you are now…".
- They are scored by the heuristic and flagged `possible_prompt_injection`.
- The guards above also limit what a manipulated model output can do.

**Provider outages:**
- The answer is stored as `evaluation_failed` and the interview continues.
- `POST …/retry-evaluation` re-evaluates later. It returns 503 `AI_UNAVAILABLE` if the provider is still down, and stored state is unchanged.
- The session completes only once nothing awaits evaluation, or when the user finishes it.

**Database guarantees:**
- `overall_score` can be set only when `status = 'evaluated'`.
- `answer_text` must exist unless the row is `pending` or `skipped`.
- Scores are 0–10.

So an unanswered question cannot hold a score.

**Disclaimer.** Every summary, response and PDF says: *practice feedback, an estimate, not a hiring decision*.

## 5. History and analytics

- `GET /interviews/sessions` returns history, filtered by status and category.
- `GET /interviews/sessions/{id}` returns the session with every question, answer and feedback item, and the summary.
- `summarize()` is deterministic and counts only evaluated answers. It returns:
  - asked, evaluated, skipped and unevaluated counts;
  - the overall score, per-criterion averages and per-category averages;
  - the strongest criteria and the focus areas;
  - the most frequently missed concepts;
  - evaluation sources.
- `GET /interviews/analytics` covers completed sessions: a timeline, overall and per-criterion averages, by-category averages, frequently missed concepts, and the trend (the mean of the last 3 sessions minus the 3 before; null without enough history).
- `GET /interviews/sessions/compare?ids=` compares 2–5 completed sessions side by side, with per-criterion series.

## 6. PDF reports

| Endpoint | Contents |
|---|---|
| `GET /analyses/{id}/report?format=pdf` | Score and confidence, disclaimer, summary and strengths, component breakdown, skills with resume evidence, recommendations, skill gaps, roadmap (if created), practice questions, versions |
| `GET /analyses/{id}/skill-gaps/report` | Existing skills, each gap with job evidence, project ideas and resources |
| `GET /roadmaps/{id}/report` | Milestones by level with objectives, practice, project, status and notes |
| `GET /interviews/sessions/{id}/report` | Scores by criterion, concepts to review, each question with answer and feedback; skipped or unevaluated answers are labelled, never scored |

**Rendering:**
- PDFs are rendered with PyMuPDF's Story API (HTML/CSS to paginated A4). No browser is involved and nothing is fetched over the network.
- Rendering runs in a worker thread so it doesn't block the event loop.
- Pages are numbered "page N of M" with the generation date.
- Every user, document and LLM string is HTML-escaped, so a resume containing `<script>` or links prints literally.
- Output is capped at 200 pages.
- Any rendering failure is logged and returns 500 `REPORT_FAILED` with a generic message. Internal details never reach the client.
- Downloads are always `attachment`, `no-store`, `nosniff`, with a sandbox CSP.
- Reports count against `REPORT_GENERATIONS_PER_HOUR`.

## 7. Limits and configuration

| Setting | Default | Applies to |
|---|---|---|
| `ROADMAP_REQUESTS_PER_HOUR` | 30 | New roadmaps (returning an existing one is free) |
| `QUESTION_GENERATIONS_PER_HOUR` | 30 | Generate calls |
| `INTERVIEW_SESSIONS_PER_HOUR` | 20 | New sessions |
| `INTERVIEW_ANSWERS_PER_HOUR` | 200 | Answers (each may call the LLM) |
| `REPORT_GENERATIONS_PER_HOUR` | 60 | PDF downloads |
| `INTERVIEW_ANSWER_MAX_CHARS` | 8000 | Answer length |

Each LLM call is capped at `LLM_TIMEOUT_S × (LLM_MAX_RETRIES + 1) + 10` seconds, with at most 2 attempts on invalid output (provider errors are not retried beyond the client's own `LLM_MAX_RETRIES`). The generator and evaluator, with their HTTP clients, are created once per process. Prompts carry at most 40 recent questions in the "avoid" list.

## 8. Design decisions

- **The mock interview is a database-backed state machine, not a LangGraph graph.** The original roadmap said "mock-interview graph". Each step is one user request, and state must survive reloads and devices, so rows plus row locks are simpler and more robust than checkpointing a graph per answer. LangGraph is still used for the multi-step background analysis, where it fits.
- **Roadmaps and skill-gap reports are deterministic** (curated catalog, no LLM), so resources can't be hallucinated. Links are official documentation or labelled search suggestions.
- **The offline paths are honest.** Template questions and heuristic scores are labelled by `source` and in the feedback text, and are never presented as AI output.
- **Unanswered questions are never scored**, enforced by service logic, the summary, and database CHECKs.
- **Migration 0006** replaces the old category set (technical, language, framework, database) with the 19 categories. Existing rows are mapped as follows:
  - technical → system_design
  - language → python
  - framework → fastapi
  - database → dbms

  Downgrade maps them back.

## 9. Tests

- `tests/unit/test_interview_ai.py` covers:
  - bank coverage, personalization and exclusions;
  - LLM generation with scripted models: valid output, invalid output then fallback, provider failure, top-up;
  - heuristic scoring, guards and injection detection.
- `tests/unit/test_learning_and_reports.py` covers:
  - planner rules, resources, catalog integrity;
  - the summary never scoring unanswered questions;
  - PDF pagination, escaping and failure.
- `tests/integration/test_advanced_ai.py` (through the API) covers:
  - skill gaps;
  - the roadmap lifecycle, validation, duplicates, an empty roadmap, concurrent creation;
  - question generation, dedup, filters, pagination;
  - LLM, invalid-output and outage generation;
  - the full mock-interview flow with follow-ups, answer validation and every invalid transition, skips, concurrent answers;
  - evaluator outage and retry, invalid LLM evaluation, prompt injection, interrupted sessions, running out of questions;
  - cross-user access on every endpoint, authentication and CSRF, PDF failure, report rate limiting.
- `tests/integration/test_migrations.py` checks every model CHECK constraint exists by name (`alembic check` doesn't compare them), plus the 0006 objects.

## 10. Real AI providers

Question generation, answer evaluation, follow-ups and analysis narratives use the configured `LLM_PROVIDER` (`openai` or `gemini`). Embeddings use `EMBEDDING_PROVIDER`. Roadmaps and skill-gap reports never call an LLM, and neither does the score.

- **Models.** For Gemini, prefer `gemini-3.5-flash`. The installed `langchain-google-genai` reroutes `gemini-2.5-flash` and `gemini-2.5-pro` to newer models that use fixed sampling. For those models the backend sends no temperature (logged as `llm_fixed_sampling`), so their output is less repeatable. Scores are unaffected, because they never depend on model output.
- **Contract tests.** `tests/unit/test_provider_contracts.py` runs the real OpenAI and Gemini client code against a local stub. It covers structured output, rejection of invalid output, retries on 429, immediate failure on 401 without leaking the key, and embedding sizes.
- **Manual check.** `uv run python -m scripts.provider_smoke` makes one real extraction and one embedding call with the configured keys. **Status: not yet run against real providers**, because no keys were available in Phase 10. Steps and expected output: [DEPLOYMENT.md](DEPLOYMENT.md#real-ai-provider-verification).
