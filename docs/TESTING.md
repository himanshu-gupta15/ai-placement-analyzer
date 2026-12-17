# Testing

How the AI Placement Analyzer is tested, how to run each layer, and what the last full run showed.

| Layer | Where | Needs | Runs in CI |
|---|---|---|---|
| Backend unit | `backend/tests/unit` | nothing | yes |
| Backend integration | `backend/tests/integration` | Postgres + pgvector, Redis, Mailpit | yes (`REQUIRE_INTEGRATION=1`) |
| Migration round-trip | `tests/integration/test_migrations.py` | Postgres + pgvector | yes, as its own step |
| AI provider contracts | `tests/unit/test_provider_contracts.py` | nothing (local stub server) | yes |
| Frontend unit and component | `frontend/src/**/*.test.ts(x)` (Vitest) | nothing | yes |
| Acceptance (28 steps + isolation) | `backend/scripts/acceptance.py` | the Docker stack | yes (`e2e` job) |
| Browser end-to-end | `frontend/e2e/workflow.spec.ts` (Playwright) | the Docker stack | yes (`e2e` job) |
| Real AI providers | `backend/scripts/provider_smoke.py` | real API keys | **no** (manual, see below) |

AI providers are faked everywhere except the manual smoke check, so no test needs an API key. The fakes are deterministic, which keeps scores reproducible in tests; they are never available in production (`ENV=production` refuses `fake` providers).

## Backend

```bash
docker compose up -d db redis mailpit         # integration tests need these
cd backend
uv run ruff check . && uv run ruff format --check .
uv run mypy app                               # strict; the contract covers app/
REQUIRE_INTEGRATION=1 uv run pytest -W error  # unit + integration, warnings are errors
uv run pytest tests/unit                      # unit only, no services
```

- `TEST_DATABASE_URL` must name a database containing `test`: its schema is dropped and rebuilt. `TEST_REDIS_URL` uses Redis DB 15, which is flushed. `TEST_MAILPIT_URL` is read for verification and reset links.
- Without the services, integration tests are skipped; `REQUIRE_INTEGRATION=1` turns a skip into a failure, so a missing service can never pass silently.
- `-W error` makes every warning (deprecations, unclosed sockets, provider warnings) a failure.
- Unit tests that import the worker module set their own throwaway environment, so the suite runs on a machine without `.env` (as CI does).

What the suites cover, briefly:

- **Scoring:** fixed inputs give fixed scores; the overall score equals the weighted sum of its parts; the LLM never sets a score.
- **Isolation:** every repository and retrieval query filters by owner; another user's IDs give 404, never 403 or data.
- **Auth:** cookies, CSRF, refresh rotation and reuse detection, lockout, rate limits, verification and reset through real email in Mailpit.
- **Documents:** realistic PDF/DOCX fixtures, content-based type checks, zip bombs, evidence offsets; S3 against an in-process moto server.
- **Workflow:** LangGraph analysis end to end with the real ARQ worker, retries, degraded steps and checkpoint cleanup.
- **Production profile** (`test_production_profile.py`): CORS, hidden docs, protected metrics, HSTS, `__Secure-` cookies, and refusal of each unsafe setting.
- **Observability:** request and job IDs in logs, log redaction, worker job metrics, queue gauges, the worker metrics server and its token.

### Provider contract tests

`test_provider_contracts.py` runs the real OpenAI and Gemini client code against a local HTTP stub (`OPENAI_BASE_URL`, `GOOGLE_GEMINI_BASE_URL`). For each provider it checks:

- the structured-output request and response parsing;
- invalid model output is rejected, not stored;
- 429 is retried and 401 fails at once, without the key in the error;
- embedding size is checked and a wrong size is rejected.

It also checks that Gemini models with fixed sampling are called without a temperature. These tests show that the integration code works; they do **not** show that a real account, model name or quota works. That needs the manual smoke check.

### Real-provider smoke check (manual)

```bash
cd backend
# with LLM_PROVIDER / EMBEDDING_PROVIDER and the matching key set in the environment or .env
uv run python -m scripts.provider_smoke
```

It refuses to run with fake providers, makes one structured extraction and one embedding call, prints the model, latency, token use and embedding size, and ends with `RESULT: PASS` or `RESULT: FAIL`. It costs a few cents at most. **Status: not yet run**: no provider keys were available when Phase 10 was verified. See [DEPLOYMENT.md](DEPLOYMENT.md) for the full manual verification steps.

## Frontend

```bash
cd frontend
npm ci
npm run lint && npm run typecheck && npm test   # ESLint, tsc, Vitest
npm run build                                   # production build
```

### Playwright

Two tests: the complete workflow through the UI, and redirects of protected pages to login. The workflow test also:

- registers a second user, opens the first user's analysis URL and expects "not found" with no score shown;
- tries to delete a resume that an analysis still uses (refused), then deletes it after the analysis.

Against the Docker stack (what CI does):

```bash
docker compose up -d --build --wait
cd frontend && npx playwright install chromium
E2E_BASE_URL=http://localhost:3000 npx playwright test
```

Without `E2E_BASE_URL` Playwright starts `next start` itself (run `npm run build` first) against the API on `:8000`. Email verification goes through Mailpit.

## Acceptance run

`backend/scripts/acceptance.py` drives the whole product through the public API, the same calls the frontend makes. It then checks the **results**, not just status codes: database rows, vectors, offsets, scores, files on the storage volume and deletions.

```bash
docker compose up -d --build --wait
cd backend
uv run python scripts/acceptance.py --compose-dir .. --report /tmp/acceptance.json
```

Safety:

- It refuses to run unless the API, Mailpit and database hosts are local, so it cannot touch production data.
- Its own database connection is read-only.
- It creates two throwaway accounts and deletes them at the end, even when a step fails.

Exit code 0 only if every check passed.

Result of the last run (Docker stack built from the Phase 10 images, fake AI providers): **30/30 checks passed** (28 workflow steps and 2 isolation checks).

| # | Step | What was checked |
|---|---|---|
| 0 | Second account | user B registered, verified and logged in |
| 1 | Register | user row created unverified; upload before verification refused (`403 EMAIL_NOT_VERIFIED`) |
| 2 | Verify email | token from Mailpit accepted; `is_verified` true; token marked used |
| 3 | Log in | 3 `__Secure-` cookies; `/users/me` correct; write without CSRF header refused (403) |
| 4 | Upload resume | stored SHA-256 equals the uploaded file's |
| 5 | Extract resume | 8 sections, 12 technical skills, each quote found at its stored offsets |
| 6 | Create job | job stored for the user |
| 7 | Extract requirements | 14 requirements, each quoting the JD |
| 8 | Embeddings | resume 8/8 and job 4/4 chunks embedded |
| 9 | pgvector | `vector` column, 1536 dimensions; cosine KNN query works |
| 10 | Retrieval | 5 results, all owned by the user; vector and keyword methods |
| 11 | LangGraph analysis | completed; 10 matches, 2 gaps, 4 recommendations; checkpoints cleaned up |
| 12 | Deterministic score | 68.32 = Σ effective_weight × score; an independent re-run gave 68.32 |
| 13 | Evidence | 16 quotes equal the resume text at their offsets; every match has evidence |
| 14 | Recommendations | 4, addressing the missing skill |
| 15 | Skill gaps | consistent with the analysis |
| 16 | Roadmap | 4 milestones, 87 h |
| 17 | Milestone | completed; progress 0.25; hours left updated |
| 18 | Questions | 5 generated |
| 19 | Mock interview | session with 5 planned questions, up to 2 follow-ups |
| 20 | Answers | stored and evaluated |
| 21 | Follow-up | asked, linked to its parent, answered and evaluated |
| 22 | Feedback | on every answer; session completed |
| 23 | History | session listed; 6 answers stored |
| 24 | PDF reports | 4 PDFs (analysis, skill gaps, roadmap, interview), 70–80 KB each |
| 25 | Download | file byte-identical; another user gets 404 |
| 0 | Isolation | user B: 8 reads → 404, 3 writes refused, search and 4 lists empty |
| 26 | Delete resume | 409 while in use; 204 after its analyses are deleted; chunks and file removed |
| 27 | Delete account | 204; cookies cleared; confirmation email sent |
| 28 | Deletion and retention | 0 rows in 19 user tables, 0 checkpoints; audit rows kept without the user link; login refused |

With fake providers, the narrative, questions and evaluations come from templates. The scoring, retrieval, storage and isolation paths are the same as in production.

## CI

`.github/workflows/ci.yml` runs on every pull request and on pushes to `main`. Make these job names required checks in branch protection:

| Job | Steps |
|---|---|
| `Backend (ruff, format, mypy, pytest)` | lint, format, `mypy app`, migration round-trip, `pytest -W error` with `REQUIRE_INTEGRATION=1` against service containers, `pip-audit` |
| `Frontend (lint, typecheck, test, build)` | ESLint, tsc, Vitest, production build, `npm audit --omit=dev --audit-level=high` |
| `Docker images (build)` | builds both images; checks they run as non-root and that the backend image refuses an unsafe production configuration |
| `End-to-end (Docker stack, Playwright, acceptance)` | starts the full Compose stack from the built images, then runs the acceptance script and Playwright; uploads the reports; always removes the stack |

The e2e job writes a `.env` from `.env.example` with a random signing key that is never printed. No real secrets are used in CI.

## Last full regression (Phase 10)

| Check | Result |
|---|---|
| Backend ruff / format | clean / 216 files formatted |
| Backend mypy (`app`, strict) | no issues in 164 files |
| Backend pytest `-W error`, `REQUIRE_INTEGRATION=1` | 655 passed |
| Backend unit only, no `.env` (CI simulation) | 424 passed |
| Migrations round-trip | passed (included above) |
| pip-audit (runtime) | no known vulnerabilities (4 orjson advisories ignored; see SECURITY.md) |
| Frontend lint / typecheck | clean |
| Frontend Vitest | 39/39 |
| Frontend build | 28 routes |
| npm audit | 0 vulnerabilities |
| Acceptance | 30/30 |
| Playwright against the Docker frontend | 2/2 |
| Real OpenAI / Gemini | **not run** at the time: no credentials (contract tests only). Gemini was checked later, see below |

The GitHub Actions workflows were checked with actionlint and their schemas, and the backend and e2e steps were run locally. They now run on GitHub for every pull request.

### Live demo check (December 2026)

Run through the public site with real Gemini (`gemini-3.5-flash-lite`, `gemini-embedding-001`) and a throwaway account, which was then deleted:

| Check | Result |
|---|---|
| Sign-up and login | passed; the account was marked as verified by hand, because email sending was not configured yet |
| Resume and job description processing | passed after two fixes: longer AI model names, and answers cut off by a low output limit. The second was confirmed with real Gemini locally, not by a new live run |
| Analysis with an AI-written summary, roadmap, file download, account deletion | passed |
| Real email delivery, PDF reports on the live site, OpenAI | **not verified yet** |
