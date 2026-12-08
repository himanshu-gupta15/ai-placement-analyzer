# AI Placement Analyzer

Compares a resume with a job description. It produces a reproducible, explainable compatibility score, a skill-gap roadmap, interview questions and AI mock interviews.

**Status:** Phase 2 of 10 (backend foundation) is complete. Authentication, document processing, the AI pipeline and the frontend come in later phases; see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#14-development-roadmap).

## Architecture at a glance

```
Next.js (later phase) ──/api/*──► FastAPI ──► PostgreSQL 16 + pgvector
                                    │   └───► Redis ◄── ARQ worker (background jobs)
```

- **backend/**: FastAPI, async SQLAlchemy 2, Alembic, ARQ, structlog. Layers: `api` (thin routers) → `services` (business logic) → `repositories` (data access) → `models`. AI code lives in `app/ai`.
- **One transaction per unit of work.** Each request or job runs in a single transaction: committed on success (before the response is sent), rolled back on any error.
- **Data isolation is enforced by the database.** Child tables use composite foreign keys such as `(resume_id, user_id) → resumes(id, user_id)`, so a row can never point at another user's data.
- **Reproducibility.** Every analysis stores its LLM and embedding models, embedding size, prompt version, scoring version and full config snapshot (`analysis_config`, `config_hash`). See [`app/ai/config.py`](backend/app/ai/config.py).
- **Embeddings are configurable.** Provider, model and dimension are settings; see [docs/EMBEDDINGS.md](docs/EMBEDDINGS.md).

Full design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Prerequisites

- Docker with Docker Compose v2
- [uv](https://docs.astral.sh/uv/), to run the backend on the host; it installs Python 3.12 automatically

## Quick start (everything in Docker)

```bash
cp .env.example .env            # fake AI providers by default: no API keys needed
docker compose up -d --build    # db, redis, mailpit, migrate (one-shot), backend, worker
curl localhost:8000/api/v1/health/ready
```

| Service | URL / port (host) |
|---|---|
| API | http://localhost:8000 (docs: http://localhost:8000/api/docs) |
| PostgreSQL | `localhost:5434` |
| Redis | `localhost:6381` |
| Mailpit (dev mail inbox) | http://localhost:8026 |

Host ports are configurable in `.env` (`POSTGRES_HOST_PORT`, `REDIS_HOST_PORT`, `MAILPIT_*`). They are bound to `127.0.0.1` only.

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

### Using a real LLM

Set `LLM_PROVIDER=openai` (or `gemini`), `LLM_MODEL`, and `OPENAI_API_KEY` (or `GOOGLE_API_KEY`) in `.env`, and the same for `EMBEDDING_*`. Keys are only ever read by the backend; never put them in frontend env files.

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
- **Schema:** 17 tables; see [docs/ARCHITECTURE.md §5](docs/ARCHITECTURE.md#5-database-schema).

## Background jobs (Redis + ARQ)

- Services enqueue work through `TaskQueue` (`app/tasks/queue.py`). Passing a `job_id` makes enqueueing idempotent: a second job with the same ID is refused.
- The worker (`app/tasks/worker.py`) owns its own DB engine and Redis client and runs every job in one transaction. Its heartbeat key is shown as `worker` in the readiness check.
- Current job: `purge_expired_tokens` (hourly cron).

## Health checks

| Endpoint | Meaning |
|---|---|
| `GET /api/v1/health/live` | The process is up. No dependencies are checked. |
| `GET /api/v1/health/ready` | `ok`, `degraded` (Redis, worker or vector index missing) or `unavailable` (database, schema or pgvector problem; HTTP 503). |

## Tests and quality checks

```bash
docker compose up -d db redis     # integration tests need these
cd backend
uv run pytest                     # unit + integration
uv run pytest tests/unit          # unit only (no services)
uv run ruff check app tests migrations && uv run ruff format --check app tests
uv run mypy app                   # strict
```

- Integration tests use `TEST_DATABASE_URL` (a database whose name must contain `test`; the schema is dropped and rebuilt) and `TEST_REDIS_URL` (Redis DB 15, which is flushed).
- Without those services, the integration tests are **skipped**. Set `REQUIRE_INTEGRATION=1` to make them fail instead; CI will set this.
- AI providers are always faked in tests, so no API keys are needed.

## Operational CLI

```bash
uv run python -m app.cli check-config          # validate env, print safe summary + config hash
uv run python -m app.cli vector-status         # chunks per embedding model/dim, indexes present
uv run python -m app.cli ensure-vector-index --dim 768
uv run python -m app.cli drop-vector-index --dim 1536
```

## Repository layout

```
backend/
  app/
    api/          deps.py (dependency injection), v1/ routers
    core/         config, logging, errors, middleware, redis
    db/           declarative base, engine/session, pgvector helpers
    models/       SQLAlchemy models (17 tables)
    schemas/      Pydantic request/response models
    services/     business logic
    repositories/ data access (from Phase 3)
    ai/           analysis config + versions; chains, graphs, retrieval (later phases)
    tasks/        ARQ worker, queue, jobs
    cli.py        operational commands
  migrations/     Alembic
  tests/          unit/ and integration/
docs/             ARCHITECTURE.md, EMBEDDINGS.md
docker-compose.yml, .env.example
```

## Security notes

- `.env` is git-ignored; only `.env.example` (no secrets) is committed.
- Logs redact passwords, tokens, API keys, cookies and credentials embedded in URLs.
- Error responses never include stack traces, SQL or submitted values.
