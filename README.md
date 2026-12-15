# AI Placement Analyzer

Compares a resume with a job description. It produces a reproducible, explainable compatibility score, a skill-gap roadmap, interview questions and AI mock interviews.

**Status:** all 10 phases are complete. Every feature is usable through the UI, the system has been audited and hardened ([docs/SECURITY.md](docs/SECURITY.md)), and it ships with production images, CI and deployment configuration ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)). It has not been deployed to a live environment yet, and real OpenAI/Gemini calls are still to be verified with real keys ([docs/TESTING.md](docs/TESTING.md)). API reference: [docs/API.md](docs/API.md). Scoring: [docs/SCORING.md](docs/SCORING.md). Workflow and API: [docs/ANALYSIS.md](docs/ANALYSIS.md). Roadmaps, questions, mock interviews and reports: [docs/ADVANCED_AI_FEATURES.md](docs/ADVANCED_AI_FEATURES.md).

## Architecture at a glance

```
Next.js (frontend/) ──/api/*──► FastAPI ──► PostgreSQL 16 + pgvector
                                    │   └───► Redis ◄── ARQ worker (background jobs)
```

- **backend/**: FastAPI, async SQLAlchemy 2, Alembic, ARQ, structlog. Layers: `api` (thin routers) → `services` (business logic) → `repositories` (data access) → `models`. AI code lives in `app/ai`.
- **One transaction per unit of work.** Each request or job runs in a single transaction: committed on success (before the response is sent), rolled back on any error.
- **Data isolation is enforced by the database.** Child tables use composite foreign keys such as `(resume_id, user_id) → resumes(id, user_id)`, so a row can never point at another user's data.
- **Reproducibility.** Every analysis stores its LLM and embedding models, embedding size, prompt version, scoring version and full config snapshot (`analysis_config`, `config_hash`). See [`app/ai/config.py`](backend/app/ai/config.py).
- **Embeddings are configurable.** Provider (OpenAI, Gemini, Hugging Face, or offline), model and dimension are settings; see [docs/EMBEDDINGS.md](docs/EMBEDDINGS.md).
- **Retrieval (RAG):** processed documents are chunked along their sections, embedded in the background and stored in pgvector. Search fuses vector, full-text and exact skill-term matches, and always filters by the owner in SQL. Every result cites its document, section, page and character offsets. See [docs/RAG.md](docs/RAG.md).

- **Documents:** PDF/DOCX resumes (with versions) and job descriptions (pasted or uploaded) are validated from their content, stored under generated keys (local disk or S3), and processed in the background. A worker extracts text page by page, finds sections and runs LangChain structured extraction. Every extracted item must quote the document (with page references), or it is dropped. See [docs/DOCUMENT_PROCESSING.md](docs/DOCUMENT_PROCESSING.md).
- **Authentication:** Argon2id passwords. Sessions use HttpOnly cookies: a 15-minute JWT plus a rotating refresh token with reuse detection, and a CSRF double-submit token. Also included: email verification, password reset, rate limiting and lockout, and an audit log. See [docs/AUTH.md](docs/AUTH.md).

Full design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Prerequisites

- Docker with Docker Compose v2
- [uv](https://docs.astral.sh/uv/), to run the backend on the host; it installs Python 3.12 automatically

## Quick start (everything in Docker)

```bash
cp .env.example .env            # fake AI providers by default: no API keys needed
# replace the JWT_SECRET_KEY placeholder (production refuses it), e.g. with: python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
docker compose up -d --build --wait   # db, redis, mailpit, migrate (one-shot), backend, worker, frontend
curl localhost:8000/api/v1/health/ready
```

| Service | URL / port (host) |
|---|---|
| Web app | http://localhost:3000 |
| API | http://localhost:8000 (docs: http://localhost:8000/api/docs) |
| Worker metrics | http://localhost:9101/metrics |
| PostgreSQL | `localhost:5434` |
| Redis | `localhost:6381` |
| Mailpit (dev mail inbox) | http://localhost:8026 |

Host ports are configurable in `.env` (`POSTGRES_HOST_PORT`, `REDIS_HOST_PORT`, `MAILPIT_*`, `WORKER_METRICS_HOST_PORT`). They are bound to `127.0.0.1` only. The backend and frontend containers are built from the same production Dockerfiles used for deployment (non-root, no dev dependencies).

## Frontend

Compose already serves a production build on :3000. For hot reload, stop that container and run the dev server:

```bash
docker compose up -d --build && docker compose stop frontend   # the API must be running on :8000
cd frontend
npm ci
npm run dev                       # http://localhost:3000
```

- The browser only talks to its own origin: Next.js forwards `/api/*` to `BACKEND_URL` (default `http://localhost:8000`, read at build time). No API keys or backend secrets exist in the frontend.
- Register at http://localhost:3000/register, then open the verification link from Mailpit (http://localhost:8026).
- `npm run typecheck`, `npm run lint`, `npm test` (Vitest), `npm run test:e2e` (Playwright: builds nothing, so run `npm run build` first; it starts `next start` and needs the Docker stack), `npm run gen:api` (regenerate API types after backend schema changes; see [frontend/README.md](frontend/README.md)).
- Design and behaviour: [docs/ARCHITECTURE.md §12](docs/ARCHITECTURE.md#12-frontend).

## Backend development on the host

```bash
docker compose up -d db redis mailpit
cd backend
uv sync                                   # creates .venv with all deps
uv run alembic upgrade head               # apply migrations
uv run uvicorn app.main:create_app --factory --reload
uv run arq app.tasks.worker.WorkerSettings   # in another terminal
```

Settings are read from environment variables, or from `.env` in `backend/` or the repo root. They are validated at startup: a missing or invalid variable stops the process with a list of every problem, and values are never printed. `uv run python -m app.cli check-config` shows the resolved configuration safely.

### Authentication in development

- `.env.example` sets `COOKIE_SECURE=true`. Browsers accept `Secure` cookies on `http://localhost`, so this works locally. Use `COOKIE_SECURE=false` only when you reach the API through a plain-HTTP hostname other than `localhost`; production refuses it.
- All emails (verification, password reset, notices) are sent by the worker to **Mailpit**, so open http://localhost:8026 to click the links. Links point to `FRONTEND_URL`.
- Rate limits and login lockout use Redis. If Redis is unreachable, `RATE_LIMIT_REDIS_FAILURE_MODE` applies: `local` (default) keeps enforcing limits with in-process counters, `closed` returns 503, and `open` (development only) skips them. `RATE_LIMIT_ENABLED=false` turns them off, in development only.
- Document endpoints need a **verified** email: click the link in Mailpit after registering.
- Endpoints, cookies, CSRF header, error codes and the frontend refresh contract are in [docs/AUTH.md](docs/AUTH.md).

### Using a real LLM

Set `LLM_PROVIDER=openai` (or `gemini`), `LLM_MODEL`, and `OPENAI_API_KEY` (or `GOOGLE_API_KEY`) in `.env`, and the same for `EMBEDDING_*` (embeddings can also use `huggingface` with `HUGGINGFACE_API_KEY`). Retune `RETRIEVAL_MIN_SIMILARITY` for the model ([docs/RAG.md §4](docs/RAG.md#4-retrieval)). Keys are only ever read by the backend; never put them in frontend env files. With `LLM_PROVIDER=fake`, document extraction uses a deterministic rule-based extractor, so the whole pipeline runs offline. Then run `cd backend && uv run python -m scripts.provider_smoke` to check the keys and models with one real call. For Gemini prefer `gemini-3.5-flash`: the installed client reroutes `gemini-2.5-*` to fixed-sampling models ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).

### Documents in development

```bash
# after logging in (cookies in jar.txt) and verifying your email:
curl -b jar.txt -H "X-CSRF-Token: <csrf cookie value>" \
     -F "file=@resume.pdf;type=application/pdf" -F "title=My resume" localhost:8000/api/v1/resumes   # 202
curl -b jar.txt localhost:8000/api/v1/resumes/<resume_id>/versions/<version_id>                   # poll processing.status
```

Files go to `STORAGE_LOCAL_ROOT` (`./var/storage` on the host, which is git-ignored; the `documents` volume at `/data/storage` in Docker).

### Analyses in development

```bash
curl -b jar.txt -H "X-CSRF-Token: <csrf>" -H "Idempotency-Key: $(uuidgen)" -H "Content-Type: application/json" \
     -d '{"resume_version_id":"<version_id>","job_description_id":"<job_id>"}' localhost:8000/api/v1/analyses  # 202
curl -b jar.txt localhost:8000/api/v1/analyses/<analysis_id>                                # poll status / progress_step
curl -b jar.txt -OJ "localhost:8000/api/v1/analyses/<analysis_id>/report?format=md"
```

The worker runs the analysis (LangGraph, with checkpoints in the `langgraph` schema). With `LLM_PROVIDER=fake`, the explanations use the deterministic template. The score never depends on the LLM.

### Roadmaps and interview practice in development

```bash
curl -b jar.txt localhost:8000/api/v1/analyses/<analysis_id>/skill-gaps
curl -b jar.txt -H "X-CSRF-Token: <csrf>" -H "Content-Type: application/json" \
     -d '{"analysis_id":"<analysis_id>"}' localhost:8000/api/v1/roadmaps                       # 201
curl -b jar.txt -H "X-CSRF-Token: <csrf>" -H "Content-Type: application/json" \
     -d '{"analysis_id":"<analysis_id>","count":10}' localhost:8000/api/v1/interviews/questions/generate
curl -b jar.txt -H "X-CSRF-Token: <csrf>" -H "Content-Type: application/json" \
     -d '{"analysis_id":"<analysis_id>","duration_minutes":30}' localhost:8000/api/v1/interviews/sessions
curl -b jar.txt -OJ "localhost:8000/api/v1/analyses/<analysis_id>/report?format=pdf"
```

With `LLM_PROVIDER=fake`, questions come from the curated offline bank (`source: "template"`) and answers are scored by an offline heuristic whose feedback says so. Feedback is always an estimate, never a hiring prediction.

## Database

- **Engine:** PostgreSQL 16 with the `vector` (pgvector) and `citext` extensions, both created by the first migration.
- **Connection pool:** settings `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_S`, `DB_POOL_RECYCLE_S`, with pre-ping enabled. Each connection sets `statement_timeout` from `DB_STATEMENT_TIMEOUT_MS`. If the database is unreachable, the API returns `503 DATABASE_UNAVAILABLE` (with `Retry-After`) instead of a stack trace.
- **Migrations:**
  ```bash
  cd backend
  uv run alembic upgrade head                                 # apply
  uv run alembic revision --autogenerate -m "describe change" # after changing models; review the file!
  uv run alembic check                                        # fails if models and migrations differ
  uv run alembic downgrade -1                                 # roll back one revision
  ```
  In Docker, the `migrate` service runs `alembic upgrade head`, and the backend and worker start only after it succeeds. `/api/v1/health/ready` reports `schema: outdated` if the database is behind the code.
- **Schema:** 22 tables; see [docs/ARCHITECTURE.md §5](docs/ARCHITECTURE.md#5-database-schema).

## Background jobs (Redis + ARQ)

- Services enqueue work through `TaskQueue` (`app/tasks/queue.py`). Passing a `job_id` makes enqueueing idempotent: a second job with the same ID is refused.
- The worker (`app/tasks/worker.py`) owns its own DB engine and Redis client and runs every job in one transaction. Its heartbeat key is shown as `worker` in the readiness check.
- Jobs:
  - `send_email`: queued only after the request's transaction commits; makes up to 4 attempts with backoff.
  - `purge_expired_tokens`: hourly cron that removes expired refresh, reset and verification tokens.
  - `process_document`: extracts and analyzes one uploaded resume version or job description. It is dispatched after the upload commits, with an idempotent job id, and retried with backoff on transient failures.
  - `index_document`: chunks and embeds a processed document for retrieval. It is queued when processing completes, and by re-index requests.
  - `recover_stalled_documents`: cron (every 5 min) that re-dispatches lost processing and indexing jobs, and documents whose worker died (expired lease).
  - `purge_deleted_files`: cron (every 10 min) that finishes file deletions that could not complete right away, and removes orphaned uploads.

## Health checks

| Endpoint | Meaning |
|---|---|
| `GET /api/v1/health/live` | The process is up. No dependencies are checked. |
| `GET /api/v1/health/ready` | `ok`, `degraded` (Redis, worker, file storage or vector index missing) or `unavailable` (database, schema or pgvector problem; HTTP 503). |

## Tests and quality checks

```bash
docker compose up -d db redis mailpit   # integration tests need these
cd backend
uv run pytest                     # unit + integration
uv run pytest tests/unit          # unit only (no services)
uv run ruff check app tests migrations && uv run ruff format --check app tests
uv run mypy app                   # strict
```

- Integration tests use `TEST_DATABASE_URL` (a database whose name must contain `test`; the schema is dropped and rebuilt) and `TEST_REDIS_URL` (Redis DB 15, which is flushed).
- Without those services, the integration tests are **skipped**. Set `REQUIRE_INTEGRATION=1` to make them fail instead; CI sets it, and runs with `-W error`.
- Auth tests send real email through a real ARQ worker into Mailpit (`TEST_MAILPIT_URL`) and read the links back from its API.
- Frontend: `cd frontend && npm test` (unit and component tests) and `npm run test:e2e` (the whole workflow through the UI against the Docker stack, including email verification through Mailpit).
- Acceptance: `uv run python scripts/acceptance.py --compose-dir ..` runs the 28-step workflow plus isolation checks against the Docker stack (local hosts only).
- AI providers are always faked in tests, so no API keys are needed. Provider contract tests run the real OpenAI/Gemini client code against a local stub; `uv run python -m scripts.provider_smoke` checks real keys by hand. Document tests use realistic PDF/DOCX fixtures (`tests/fixtures/documents/`, regenerated by `uv run python -m tests.fixtures.documents.generate`), and S3 tests run against an in-process moto server.
- Full guide and the latest results: [docs/TESTING.md](docs/TESTING.md).

## Operational CLI

```bash
uv run python -m app.cli check-config          # validate env, print safe summary + config hash
uv run python -m app.cli vector-status         # chunks per embedding model/dim, indexes present
uv run python -m app.cli ensure-vector-index --dim 768
uv run python -m app.cli drop-vector-index --dim 1536
uv run python -m app.cli reembed [--dry-run]   # queue re-indexing after a model/dim change
```

## Repository layout

```
backend/
  app/
    api/          deps.py (dependency injection), cookies.py, presenters.py, v1/ routers (health, auth, users, resumes, jobs, search)
    core/         config, logging, errors, middleware, redis, security (Argon2/JWT/CSRF), rate_limit
    db/           declarative base, engine/session, pgvector helpers
    models/       SQLAlchemy models (20 tables)
    documents/    upload validation, PDF/DOCX extraction, OCR interface, normalization, sections, evidence
    storage/      file storage: local disk and S3-compatible, generated keys
    schemas/      Pydantic request/response models
    services/     business logic (auth, users, email, audit, health, resumes, jobs, processing, files, indexing, search)
    repositories/ data access (users, tokens, resumes, jobs, processing state, file deletions, chunks, indexing state)
    ai/           analysis config, extraction, evidence verification, embeddings, rag/, skills/ (taxonomy),
                  analysis/ (matching, profile, gaps, narrative), scoring/ (engine), graphs/ (LangGraph analysis)
    tasks/        ARQ worker, queue, jobs, job instrumentation, worker metrics server
    cli.py        operational commands
  migrations/     Alembic
  scripts/        acceptance.py (28-step acceptance run), provider_smoke.py (real AI provider check)
  tests/          unit/ and integration/
  Dockerfile      production image for the API, worker and migrations
frontend/
  src/app/        (marketing) landing, (auth) pages, (app) pages; layout.tsx, globals.css
  src/components/ ui/ (shadcn), app/ (shell, shared), charts/, and one folder per feature
  src/lib/api/    client.ts (the only fetch code), endpoints.ts, generated schema.d.ts, types.ts
  src/proxy.ts    optimistic redirect to /login for protected routes
  e2e/            Playwright workflow test
  Dockerfile, vercel.json
.github/          workflows/ci.yml (PR checks), workflows/deploy.yml (gated production deploy), scripts/, dependabot.yml
docs/             ARCHITECTURE, API, AUTH, DOCUMENT_PROCESSING, EMBEDDINGS, RAG, SCORING, ANALYSIS, ADVANCED_AI_FEATURES, SECURITY, TESTING, DEPLOYMENT
docker-compose.yml, .env.example, render.yaml (Render Blueprint), render.free.yaml (free single-service demo)
```

## Security notes

- `.env` is git-ignored; only `.env.example` (no secrets) is committed.
- `JWT_SECRET_KEY` must be at least 32 characters. In production, startup also refuses:
  - placeholder secrets
  - insecure cookies
  - disabled rate limiting
  - a non-https `FRONTEND_URL`
  - SMTP without TLS
- Passwords are stored only as Argon2id hashes. Refresh, reset and verification tokens are stored only as SHA-256 hashes.
- Logs redact passwords, tokens, API keys, cookies and credentials embedded in URLs.
- Error responses never include stack traces, SQL or submitted values.
- Uploaded files are untrusted:
  - The type is decided from content, with zip-bomb limits; filenames are display-only.
  - Storage keys are generated; downloads are owner-only and always `attachment`.
  - Deleting a document or an account removes its files through a retrying outbox.
- **Licence:** PDF extraction uses PyMuPDF (AGPL-3.0); see [docs/DOCUMENT_PROCESSING.md §9](docs/DOCUMENT_PROCESSING.md#9-licensing-note) before a commercial launch.
