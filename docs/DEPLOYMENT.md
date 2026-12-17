# Deployment and operations

How to run the AI Placement Analyzer in production: the images, the managed services it needs, the Render + Vercel setup this repository ships configuration for, CI/CD, migrations, backups, monitoring, real AI providers, the go-live checklist and troubleshooting.

**Status (2026-12-11).** Everything below was built and tested locally with the production images ([§ What has been verified](#what-has-been-verified)). **No production environment exists yet**: no Render, Vercel, managed database, bucket, SMTP or AI-provider account has been connected, and no live deployment has been made or verified. The go-live checklist is the remaining work.

## Contents

1. [Topology](#topology)
2. [What has been verified](#what-has-been-verified)
3. [Images](#images)
4. [Managed services](#managed-services)
5. [Render (API and worker)](#render-api-and-worker)
6. [Free demo deployment](#free-demo-deployment)
7. [Vercel (frontend)](#vercel-frontend)
8. [GitHub: CI, protection and deploys](#github-ci-protection-and-deploys)
9. [Environment variables](#environment-variables)
10. [Database: migrations and safe schema changes](#database-migrations-and-safe-schema-changes)
11. [Backup and restore](#backup-and-restore)
12. [Monitoring and alerting](#monitoring-and-alerting)
13. [Real AI provider verification](#real-ai-provider-verification)
14. [Go-live checklist](#go-live-checklist)
15. [Rollback](#rollback)
16. [Troubleshooting](#troubleshooting)

## Topology

```
 browser ──https──► Vercel: Next.js (frontend/)            same origin: https://app.example.com
                      │  /api/*  rewritten (server-side) to BACKEND_URL
                      ▼
                    Render web service: FastAPI (backend image, uvicorn)
                      │                 ▲ pre-deploy: alembic upgrade head
                      ├──► managed PostgreSQL 16 + pgvector (private network)
                      ├──► managed Redis (private network) ◄── Render worker: ARQ (same image)
                      ├──► S3-compatible bucket (private)  ◄── worker
                      ├──► SMTP provider (TLS)             ◄── worker sends all mail
                      └──► OpenAI or Gemini                ◄── worker runs extraction, analyses, interviews
```

- **One origin for the browser.** The browser only calls `https://<app domain>/api/v1/...`. Next.js forwards those requests to the API. Auth cookies are therefore first-party, host-only and `__Secure-`; no CORS is involved for the app itself. `CORS_ORIGINS` still lists the app origin (exactly, https only) for defence in depth.
- **One backend image, three commands:** API (`uvicorn`, the default), worker (`arq app.tasks.worker.WorkerSettings`), migrations (`alembic upgrade head`).
- **The API and the worker must share** the database, Redis and file storage. On platforms where services cannot share a disk (Render, Railway, Fly), use S3-compatible storage.
- `example.com` names in this document are placeholders. Use your own domains.

## What has been verified

| Item | How | Result |
|---|---|---|
| Backend image | Multi-stage build; run as `app` (uid 10001); no uv, pip, pytest or `.env` inside; `/app` read-only | Built and inspected |
| Frontend image | Next.js standalone; run as `node`; 12 traced modules, no sources or dev dependencies; no secrets or backend URL in browser chunks | Built and inspected (`grep` of `.next/static`) |
| Unsafe production config | Image default `ENV=production` with fake providers, example JWT key, no metrics token, http `FRONTEND_URL`, no SMTP TLS | Startup refused, listing every problem, printing no values |
| Full stack from images | `docker compose up --build`: db, redis, mailpit, migrate, backend, worker, frontend | All healthy; readiness `ok`; `/api` proxied by the frontend container |
| Graceful shutdown | `docker compose stop` | API drains and exits 0; worker stops taking jobs, waits, exits 0; frontend exits on SIGTERM |
| 28-step acceptance + isolation | `backend/scripts/acceptance.py` against the Docker stack | 30/30 checks passed (details in [TESTING.md](TESTING.md#acceptance-run)) |
| Playwright | UI workflow against the Docker frontend image | 2/2 passed |
| Migrations | Upgrade, `alembic check` (no drift), downgrade to base and upgrade again; URLs with `?sslmode=` | Passed (`tests/integration/test_migrations.py`) |
| Backup and restore | `pg_dump -Fc` streamed into `pg_restore` on a scratch database | Row counts, pgvector 0.8.7, schema revision, vector sizes and HNSW indexes identical |
| Workflows | `actionlint` 1.7.12 (with shellcheck), JSON-schema checks of workflows, Dependabot, `render.yaml` (Render's published schema) and `vercel.json` | Clean |
| Deploy script | `.github/scripts/render-deploy.sh` against a local stub of the Render API | Live → exit 0; `pre_deploy_failed` → exit 1 |
| OpenAI / Gemini | Contract tests: production factories, real SDKs, local stub server | 12 passed. Gemini was later checked on the live demo. **OpenAI is not verified against the real service** |
| Free single-container mode | The real image limited to 512 MB and 0.1 CPU: in-container Redis, files in the database, fake AI providers | Acceptance 30/30; peak memory 392 MiB, no OOM; restart to first response 74 s; SIGTERM exits 0 |
| Neon (free plan, PostgreSQL) | Migrations from the image to revision 0007 over its `channel_binding` URL; pgvector; TLS on the client connection | Passed |
| Live free demo | Vercel, one free Render service, Neon and Gemini, used through the public site | Sign-up, document processing, analysis, roadmap, download and account deletion passed. **Email delivery is not verified yet** |
| Full production setup (`render.yaml`), managed Redis, real bucket | — | **Not done** |

## Images

### Backend (`backend/Dockerfile`)

- **Stages:** `builder` installs the locked runtime dependencies (`uv sync --frozen --no-dev`) into `/opt/venv`; `runtime` copies only that venv plus `app/`, `migrations/` and `alembic.ini` onto the same pinned `python:3.12-slim-bookworm` (by digest). No compilers, uv or caches reach the runtime image.
- **Defaults:** `ENV=production`, `LOG_JSON=true`, `STORAGE_LOCAL_ROOT=/data/storage`. Everything else comes from the environment at run time; nothing secret is read at build time.
- **User:** `app` (uid/gid 10001). The only writable path is `/data/storage` (mount a volume there if you use local storage).
- **Port:** `$PORT` if set (Render sets it), else 8000.
- **Signals:** the command `exec`s uvicorn, so it is PID 1 and receives SIGTERM directly. It stops accepting connections and lets in-flight requests finish for up to 20 s. The worker (ARQ) stops taking jobs on SIGTERM and lets running ones finish for `WORKER_SHUTDOWN_GRACE_S` (25 s) before cancelling them; cancelled jobs are retried. Give the platform a stop timeout above that (compose: `stop_grace_period: 30s`).
- **Health:** the image's `HEALTHCHECK` calls `/api/v1/health/live`. Platforms should use `/api/v1/health/ready` for traffic decisions. The worker's check is `arq app.tasks.worker.WorkerSettings --check` (heartbeat key in Redis).
- **One process per container.** Scale with replicas, not uvicorn workers: Prometheus metrics are per process.
- **Size:** the venv is about 610 MB, mostly PyMuPDF, onnxruntime (pulled in by the PDF/text stack), numpy and the cloud SDKs.

```bash
docker build -t apa-backend backend
docker run --rm --env-file prod.env -p 8000:8000 apa-backend                          # API
docker run --rm --env-file prod.env apa-backend arq app.tasks.worker.WorkerSettings  # worker
docker run --rm --env-file prod.env apa-backend alembic upgrade head                  # migrations
```

### Frontend (`frontend/Dockerfile`)

- **Stages:** `deps` (`npm ci` from the lockfile), `builder` (`next build`), `runner` with only `.next/standalone`, `.next/static` and `public/` on the pinned `node:24-bookworm-slim`.
- **`BACKEND_URL` is a build argument, required.** Next.js resolves `rewrites()` at build time, so the API address is fixed in the image. It is server-side only; it never reaches the browser bundle.
- **User:** `node`. **Port:** `$PORT` (3000). **Health:** `GET /`.

```bash
docker build --build-arg BACKEND_URL=https://api.internal.example.com -t apa-frontend frontend
docker run --rm -p 3000:3000 apa-frontend
```

### Local production-like stack

`docker compose up -d --build` runs everything from these images, with development settings from `.env` (`ENV=development`, fake AI, Mailpit). The frontend is at http://localhost:3000, the API at :8000, worker metrics at :9101.

## Managed services

### PostgreSQL 16 with pgvector

- **Providers that offer pgvector:** Render Postgres, Neon, Supabase, AWS RDS/Aurora, Google Cloud SQL, Azure Flexible Server, Crunchy Bridge. PostgreSQL 16 is what the project is tested on.
- **Extensions:** the first migration runs `CREATE EXTENSION IF NOT EXISTS vector` and `citext`. If the application role may not create extensions, have an administrator run those two statements once, before the first deploy.
- **Roles and permissions:** the application role needs to own (or have full DML and DDL on) the `public` schema, and to create the `langgraph` schema (the LangGraph checkpointer creates its tables there on first use). Use a dedicated database and role for the app; do not use a superuser. For an extra layer, run migrations with an owner role and the app with a DML-only role.
- **TLS:** append `?sslmode=require` (or `verify-full` with `sslrootcert=`) to `DATABASE_URL` when the connection leaves a private network. The app, the migrations and the checkpointer all pass libpq options through. A `postgres://` or `postgresql://` URL is accepted and converted.
- **Connection pooling:**
  - Each API process holds up to `DB_POOL_SIZE + DB_MAX_OVERFLOW` connections (default 10 + 10). The worker holds the same, plus a small pool for the LangGraph checkpointer. Budget: `(API replicas + worker replicas) × (pool + overflow) + ~5 per worker` must stay under the server's `max_connections`, minus admin headroom. On small plans set `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5` (as `render.yaml` does).
  - **Do not put a transaction-mode pooler (PgBouncer `pool_mode=transaction`, Supabase's port 6543, Neon's `-pooler` host in transaction mode) in front of the app.** asyncpg and psycopg use prepared statements, and the app relies on session settings (`statement_timeout`). Use direct connections or session-mode pooling.
- **Timeouts:** `DB_STATEMENT_TIMEOUT_MS` (30 s) is set per connection; idle-in-transaction sessions are killed after twice that.

### Redis

- Used for the job queue (ARQ), rate limits, the worker heartbeat and short-lived status keys. **Set `maxmemory-policy noeviction`**: evicting queue keys loses jobs. Persistence (AOF or snapshots) is recommended; queued jobs are also recovered from the database by the recovery crons.
- `REDIS_URL` accepts `redis://` and `rediss://` (TLS). Keep it on the private network.
- If Redis is down, the API keeps serving (readiness `degraded`); rate limits fall back per `RATE_LIMIT_REDIS_FAILURE_MODE` (`local` default, `closed` stricter); new background work waits.

### Object storage (S3-compatible)

- AWS S3, Cloudflare R2, Backblaze B2, MinIO, etc. Set `STORAGE_BACKEND=s3`, `S3_BUCKET`, `S3_REGION`, and for non-AWS stores `S3_ENDPOINT_URL` (and `S3_FORCE_PATH_STYLE=true` for MinIO-style endpoints).
- **The bucket must be private:** block all public access, no bucket policy granting anonymous reads, no website hosting, server-side encryption on. Files are only ever served through the authenticated API. No bucket CORS is needed (the browser never talks to the bucket).
- **Least privilege:** give the app's key only `s3:PutObject`, `s3:GetObject` and `s3:DeleteObject` on the bucket's objects, and `s3:ListBucket` on the bucket (the readiness check uses `HeadBucket`). On AWS you may omit the keys and use the instance or task role.
- Enable bucket versioning (with a lifecycle rule that expires non-current versions after e.g. 30 days) if you want accidental-deletion protection. Note that this keeps deleted users' files for that period; reflect it in your privacy policy, or skip versioning.

### Email (SMTP)

- Any provider with SMTP: Amazon SES, Postmark, SendGrid, Mailgun, Resend, etc. Set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, and **one of** `SMTP_STARTTLS=true` (usually port 587) or `SMTP_USE_TLS=true` (usually 465). Production refuses SMTP without TLS.
- `MAIL_FROM` must be an address on a domain you have verified with the provider (SPF, DKIM and DMARC records), or mail will be rejected or land in spam.
- Mail is sent only by the worker, after the triggering transaction commits, with up to 4 attempts.

### AI providers

- `LLM_PROVIDER` = `openai` or `gemini`; `EMBEDDING_PROVIDER` = `openai`, `gemini` or `huggingface`. Keys (`OPENAI_API_KEY`, `GOOGLE_API_KEY`, `HUGGINGFACE_API_KEY`) live only in the backend's environment. Production refuses the fake providers.
- **Models** (check the provider's current model list on the day you go live; model names change):
  - OpenAI: chat `gpt-4o-mini` (the default) or a newer small model with tool calling; embeddings `text-embedding-3-small` with `EMBEDDING_DIM=1536` (or a reduced size such as 512).
  - Gemini: chat `gemini-3.5-flash`; embeddings `gemini-embedding-001` with `EMBEDDING_DIM` between 128 and 2000 (768 or 1536 are common). The `gemini-2.5-*` names are rerouted by Google to newer models that use fixed sampling: with them `LLM_TEMPERATURE` is ignored (the app leaves it out and logs `llm_fixed_sampling` once).
- `EMBEDDING_DIM` must be ≤ 2000 (pgvector HNSW limit) and supported by the model; startup checks this. Changing provider, model or size later requires re-embedding ([EMBEDDINGS.md](EMBEDDINGS.md)).
- With a real embedding model set `RETRIEVAL_MIN_SIMILARITY` around 0.3 (the fake provider's 0.15 is too low) and tune `ANALYSIS_SEMANTIC_MIN_SIMILARITY` with the RAG eval set ([RAG.md](RAG.md)).
- Scores never depend on the model: the LLM extracts and explains, the deterministic engine scores ([SCORING.md](SCORING.md)).

### Proxies and client IPs

Per-IP rate limits (login, register, password reset) use the client address. Behind a load balancer every request arrives from the balancer, so all users would share one limit. uvicorn's `--proxy-headers` is on in the image; tell it which proxies to trust with `FORWARDED_ALLOW_IPS`:

- On Render, Railway, Fly and similar, where the container port is only reachable through the platform's proxy, set `FORWARDED_ALLOW_IPS=*`.
- Requests reach the API through Vercel's rewrite. Vercel sets `X-Forwarded-For` to the real client. The platform proxy in front of the API appends Vercel's address; uvicorn then takes the client address from the header.
- **Residual risk:** the API's own public URL (e.g. `*.onrender.com`) is also reachable directly, and a direct caller can put any address in `X-Forwarded-For`. That only weakens per-IP limits; per-email lockout and per-user limits still apply. To close it, use a private API service reachable only from the frontend host, or put a WAF rule in front.

## Render (API and worker)

`render.yaml` is a Render Blueprint for the API (web service), the worker (background worker), PostgreSQL and Key Value (Redis). It contains no secrets.

1. In Render: **New → Blueprint**, connect the GitHub repository, select `render.yaml`.
2. Fill in the `sync: false` values when prompted on the API service; the worker copies them ([Environment variables](#environment-variables)): `FRONTEND_URL`, `CORS_ORIGINS`, the AI provider settings and key, the S3 settings, the SMTP settings and `MAIL_FROM`. `JWT_SECRET_KEY` and `METRICS_TOKEN` are generated by Render.
3. Apply. Render creates the database and Key Value instance, builds the image from `backend/Dockerfile`, runs `alembic upgrade head` as the API's pre-deploy command, and starts both services.
4. Note the two service IDs (`srv-...`) for GitHub ([below](#github-ci-protection-and-deploys)). `autoDeploy` is off in the Blueprint so only CI-tested commits are deployed.
5. Check: `curl https://<api>.onrender.com/api/v1/health/ready` should say `"status": "ok"` with `database`, `schema`, `pgvector` and `worker` all `ok`.
6. The API's health check path is `/api/v1/health/ready`: during a deploy the new version only takes traffic once the database, schema and pgvector are usable.

Notes:

- Render background workers receive no inbound traffic, so the optional worker metrics port is not reachable there. The API's `/metrics` still reports queue depth and the worker heartbeat; job and LLM detail for the worker is in its logs. To scrape the worker, run it as a Render *private service* with `WORKER_METRICS_PORT` set.
- Railway, Fly.io, ECS or Kubernetes work the same way: three commands from one image, migrations as a release or pre-deploy step, the same environment, S3 storage.

## Free demo deployment

`render.free.yaml` runs the whole backend on one free Render web service, for a demo or portfolio. The normal setup above is the one for real users.

With `RUN_ALL_IN_ONE=true` the image starts `python -m app.all_in_one`, which runs the migrations, then starts a private Redis (when `REDIS_URL` points at `127.0.0.1`), the API and the worker, each once the previous one answers. They are separate processes; if one exits, the container stops and Render restarts it.

| Part | Where | Value |
|---|---|---|
| PostgreSQL + pgvector | Neon free plan | `DATABASE_URL`: the **direct** connection string. Not the pooled one: the app sets session options that a transaction-mode pooler does not support |
| Redis | In the container, loopback only | `REDIS_URL=redis://127.0.0.1:6379/0` (set in the Blueprint). An external `rediss://` URL works too and then no local Redis starts |
| Files | In PostgreSQL | `STORAGE_BACKEND=database` (set in the Blueprint). `s3` works too |
| Email | Brevo free plan | `SMTP_HOST=smtp-relay.brevo.com`, `SMTP_USERNAME`, `SMTP_PASSWORD` (an SMTP key, not an API key), `MAIL_FROM` (a verified sender) |
| AI | Gemini or OpenAI | `LLM_*`, `EMBEDDING_*` and the matching key ([AI providers](#ai-providers)) |

Steps: **New → Blueprint**, choose the repository, set the Blueprint path to `render.free.yaml`, enter the values, apply. Then deploy the frontend as [below](#vercel-frontend) with `BACKEND_URL` set to the service's `onrender.com` address, and set `FRONTEND_URL` and `CORS_ORIGINS` to the Vercel address.

Limits to know about (provider limits as documented in December 2026; check the current ones):

- **It sleeps.** Render stops a free service after 15 minutes without requests. The next visitor waits for a cold start, which took 74 s in a local test at 0.1 CPU. Background jobs and scheduled cleanup pause with it.
- **Every stop empties Redis.** Documents and analyses are re-queued from the database by the recovery jobs. An email still waiting in the queue is lost (the user can request another), and rate-limit counters start again.
- **Free hours are shared.** All free web services in a Render workspace share 750 hours per month. When they run out, all of them stop until the next month.
- **Files use database space.** Neon's free plan has 1 GB per project for data and files together.
- **SMTP ports.** Free Render services cannot use ports 25, 465 or 587, so the Blueprint uses 2525 with STARTTLS.
- **Migrations run at start**, not before the deploy: a failing migration keeps the new version from starting.
- **The worker's own metrics are not exposed**; `/metrics` still has queue depth and the heartbeat.
- **Redis log noise.** The log may say `Possible SECURITY ATTACK detected` about once a minute. Something inside the container's own network, most likely Render's port detection, sends an HTTP request to the Redis port, and Redis drops it. Redis listens on loopback only.
- The memory test used fake AI providers. The real SDKs add some memory, so watch the first real analyses.

## Vercel (frontend)

1. **New Project** → import the repository → **Root Directory: `frontend`**. Framework preset: Next.js. `frontend/vercel.json` sets the install and build commands and turns off Vercel's own Git deployments (`git.deploymentEnabled: false`): production deploys come from the GitHub workflow after CI passes, and preview deployments, which would talk to the production API, are not created.
2. **Environment variables** (Production): `BACKEND_URL=https://<api host>` (the API's public base URL, no trailing slash). It is read at build time by `next.config.ts` and never exposed to the browser. Do not create any `NEXT_PUBLIC_` variable with a secret.
3. Add your domain (e.g. `app.example.com`). It must equal `FRONTEND_URL` and appear in `CORS_ORIGINS` on the backend.
4. Note the **Org ID** and **Project ID** (Project Settings → General) and create a **token** (Account Settings → Tokens) for GitHub.

Cookies and CSRF with production origins: the browser talks only to `https://app.example.com`. The API's `Set-Cookie` headers pass through the rewrite and are stored for that host (no `Domain` attribute, `Secure`, `SameSite` Lax/Strict). Every unsafe request echoes the CSRF cookie in `X-CSRF-Token`. `tests/unit/test_production_profile.py` checks this profile: production CORS allows only the https app origin, cookies are `__Secure-`, Secure and host-only, docs are hidden, `/metrics` needs the token, HSTS is sent.

To verify at go-live: upload a resume close to `UPLOAD_MAX_BYTES` (10 MB) through the production site. Proxy body-size and timeout limits on the frontend host apply to uploads. If uploads fail there, lower `UPLOAD_MAX_BYTES` or serve the API under the same domain through a proxy without that limit.

## GitHub: CI, protection and deploys

### Workflows

- **`.github/workflows/ci.yml`** runs on every pull request and every push to `main`:
  - `Backend (ruff, format, mypy, pytest)`: Postgres+pgvector, Redis and Mailpit as service containers; `REQUIRE_INTEGRATION=1`; `pytest -W error`; migrations; `pip-audit` (fails on any advisory except the four accepted `orjson` ones in [SECURITY.md](SECURITY.md)).
  - `Frontend (lint, typecheck, test, build)`: plus `npm audit --omit=dev --audit-level=high`.
  - `Docker images (build)`: both images; asserts they run as non-root and that the backend image refuses an unsafe production configuration.
  - `End-to-end (Docker stack, Playwright, acceptance)`: starts the whole stack from the images, runs the 28-step acceptance script and Playwright against it, uploads results.
  - No job needs secrets. Actions are pinned to commit SHAs; Dependabot (`.github/dependabot.yml`) proposes weekly updates for actions, Python, npm and base images.
- **`.github/workflows/deploy.yml`** runs when CI succeeds for a push to `main` (or by hand from `main`). It deploys exactly the commit CI tested: API (migrations first), worker, frontend (Vercel prebuilt), then smoke-checks the public URL. Until every value below is configured it only prints which are missing and deploys nothing.

### One-time setup

1. **Branch protection** for `main` (Settings → Branches): require a pull request, require status checks `Backend (ruff, format, mypy, pytest)`, `Frontend (lint, typecheck, test, build)`, `Docker images (build)` and `End-to-end (Docker stack, Playwright, acceptance)`, require branches to be up to date, block force pushes.
2. **Environment `production`** (Settings → Environments): add required reviewers (each deploy waits for approval) and restrict it to the `main` branch.
3. In that environment add:

   | Kind | Name | Value |
   |---|---|---|
   | Secret | `RENDER_API_KEY` | Render → Account Settings → API Keys |
   | Secret | `VERCEL_TOKEN` | Vercel → Account Settings → Tokens |
   | Variable | `RENDER_API_SERVICE_ID` | the API service's `srv-...` id |
   | Variable | `RENDER_WORKER_SERVICE_ID` | the worker's `srv-...` id (leave unset only for the [free demo](#free-demo-deployment), which has no separate worker) |
   | Variable | `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` | Vercel project settings |
   | Variable | `PRODUCTION_URL` | `https://app.example.com` |

Secrets are only referenced as environment variables in the deploy job, never echoed; GitHub also masks them in logs.

## Environment variables

Every backend setting, with its default. "Prod" says what production needs. The authoritative list is `backend/app/core/config.py`; `.env.example` has a commented copy for local use. The frontend has one variable, `BACKEND_URL` (build time).

### Required in production

| Variable | Prod | Notes |
|---|---|---|
| `ENV` | `production` | Image default. Turns on the production checks below, HSTS, hides `/api/docs` |
| `DATABASE_URL` | required | `postgresql://user:pass@host:5432/db?sslmode=require` (converted to asyncpg) |
| `REDIS_URL` | required | `redis://` or `rediss://` |
| `JWT_SECRET_KEY` | required, ≥ 32 chars, random | Signs access and CSRF tokens. Rotating it signs everyone out |
| `FRONTEND_URL` | `https://...` | Public site; used in email links. Must be https |
| `CORS_ORIGINS` | the app origin | Comma-separated exact origins; `*` refused |
| `METRICS_TOKEN` | random | Bearer token for `/metrics` (required while `METRICS_ENABLED=true`) |
| `LLM_PROVIDER`, `LLM_MODEL` | `openai`/`gemini` + model | Fake refused |
| `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_DIM` | real provider | Fake refused; dim ≤ 2000 and valid for the model |
| `OPENAI_API_KEY` / `GOOGLE_API_KEY` / `HUGGINGFACE_API_KEY` | for the chosen providers | Backend only |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `MAIL_FROM` | your provider | |
| `SMTP_STARTTLS` or `SMTP_USE_TLS` | one `true` | Production refuses neither |
| `STORAGE_BACKEND` + S3 settings | `s3` (or `local` with a shared absolute path) | `S3_BUCKET`, `S3_REGION`, `S3_ENDPOINT_URL` (non-AWS), `S3_ACCESS_KEY_ID` + `S3_SECRET_ACCESS_KEY` (together, or neither for role auth), `S3_FORCE_PATH_STYLE` |

### Must keep their safe values in production (startup refuses otherwise)

`COOKIE_SECURE=true` · `DB_ECHO=false` · `RATE_LIMIT_ENABLED=true` · `RATE_LIMIT_REDIS_FAILURE_MODE` = `local` or `closed` · `STORAGE_LOCAL_ROOT` absolute (local storage only).

### Tuning (defaults are production-ready)

| Area | Variables (default) |
|---|---|
| Logging, metrics | `LOG_LEVEL` (INFO), `LOG_JSON` (true in the image), `METRICS_ENABLED` (true), `WORKER_METRICS_PORT` (unset), `WORKER_METRICS_HOST` (0.0.0.0) |
| Database | `DB_POOL_SIZE` (10), `DB_MAX_OVERFLOW` (10), `DB_POOL_TIMEOUT_S` (30), `DB_POOL_RECYCLE_S` (1800), `DB_STATEMENT_TIMEOUT_MS` (30000) |
| Worker | `QUEUE_NAME` (apa:queue), `WORKER_MAX_JOBS` (10), `WORKER_JOB_TIMEOUT_S` (600), `WORKER_SHUTDOWN_GRACE_S` (25), `WORKER_POLL_DELAY_S` (0.5) |
| LLM | `LLM_TEMPERATURE` (0), `LLM_TIMEOUT_S` (60), `LLM_MAX_RETRIES` (3), `LLM_MAX_OUTPUT_TOKENS` (16384; a dense one-page resume needs about 4000), `LLM_MAX_INPUT_CHARS` (40000) |
| Embeddings | `EMBEDDING_BATCH_SIZE` (64), `EMBEDDING_TIMEOUT_S` (30), `EMBEDDING_MAX_RETRIES` (3) |
| RAG and analysis | `CHUNKING_STRATEGY` (section), `CHUNK_SIZE` (800), `CHUNK_OVERLAP` (120), `RETRIEVAL_TOP_K` (5), `RETRIEVAL_MIN_SIMILARITY` (0.3), `RETRIEVAL_HYBRID` (true), `RETRIEVAL_CANDIDATE_K` (30), `RETRIEVAL_RERANKER` (lexical), `ANALYSIS_SEMANTIC_MIN_SIMILARITY` (0.5) |
| Per-user hourly limits | `SEARCH_REQUESTS_PER_HOUR` (300), `ANALYSIS_REQUESTS_PER_HOUR` (30), `ROADMAP_REQUESTS_PER_HOUR` (30), `QUESTION_GENERATIONS_PER_HOUR` (30), `INTERVIEW_SESSIONS_PER_HOUR` (20), `INTERVIEW_ANSWERS_PER_HOUR` (200), `REPORT_GENERATIONS_PER_HOUR` (60) |
| Login protection | `LOGIN_MAX_FAILURES_PER_EMAIL` (10), `LOGIN_FAILURE_WINDOW_MINUTES` (15), `RATE_LIMIT_LOCAL_MAX_KEYS` (100000) |
| Sessions and tokens | `ACCESS_TOKEN_TTL_MINUTES` (15), `REFRESH_TOKEN_TTL_DAYS` (14), `SESSION_MAX_AGE_DAYS` (30), `REFRESH_REUSE_GRACE_SECONDS` (10), `PASSWORD_RESET_TTL_MINUTES` (30), `EMAIL_VERIFICATION_TTL_HOURS` (24), `JWT_ISSUER`, `JWT_AUDIENCE`, `COOKIE_DOMAIN` (unset = host-only, recommended) |
| Password hashing | `ARGON2_TIME_COST` (3), `ARGON2_MEMORY_COST_KIB` (65536), `ARGON2_PARALLELISM` (4) |
| Documents | `UPLOAD_MAX_BYTES` (10 MiB), `DOCUMENT_MAX_PAGES` (30), `DOCUMENT_MAX_TEXT_CHARS` (200000), `JOB_PASTE_MAX_CHARS` (50000), `DOCX_MAX_UNCOMPRESSED_BYTES` (50 MiB), `DOCX_MAX_ENTRIES` (2000), `DOCX_MAX_COMPRESSION_RATIO` (100), `OCR_PROVIDER` (none), `PROCESSING_LEASE_SECONDS` (900), `PROCESSING_MAX_ATTEMPTS` (4), `UPLOAD_ORPHAN_GRACE_MINUTES` (60), `STORAGE_TIMEOUT_S` (30) |
| Interviews | `INTERVIEW_ANSWER_MAX_CHARS` (8000) |
| Mail | `SMTP_TIMEOUT_S` (10) |
| Other | `APP_NAME`, `API_V1_PREFIX` (/api/v1; the frontend expects it) |

Not settings, but read by the runtime: `PORT` (uvicorn port), `RUN_ALL_IN_ONE` (`true` only for the [free demo](#free-demo-deployment)), `FORWARDED_ALLOW_IPS` (trusted proxies, [above](#proxies-and-client-ips)).

Check a configuration without starting anything: `docker run --rm --env-file prod.env apa-backend python -m app.cli check-config` prints a safe summary (no secret values) or every problem.

## Database: migrations and safe schema changes

- **When:** migrations run once per deploy, before the new code takes traffic (Render pre-deploy command; elsewhere a release job running `alembic upgrade head` with the same image). The API's readiness reports `schema: outdated` (503) if code is newer than the database, so a version that skipped its migration never takes traffic.
- **Order:** revisions are linear (`0001` … `0006`); `alembic upgrade head` applies the missing ones in order, each in its own transaction. CI applies them to an empty database, checks the models match (`alembic check`), downgrades to base and upgrades again.
- **Safe changes (expand, then contract).** During a deploy the old version keeps serving until the new one is healthy, so each migration must work with both versions:
  1. *Expand:* add nullable columns or new tables, add indexes `CONCURRENTLY` (in a migration with `autocommit_block()`), backfill in batches.
  2. Deploy code that uses the new shape.
  3. *Contract* in a later release: drop old columns, add `NOT NULL` after the backfill.
  Never rename or drop a column the running version reads in the same release.
- **Never run destructive operations against production** (`downgrade`, `DROP`, data rewrites) without a fresh backup and a rehearsal on a restored copy. Downgrades exist for development; in production, roll forward with a fix.
- **Rehearse** big migrations against a restored copy of production ([below](#backup-and-restore)) and time them.

## Backup and restore

- **Managed backups:** turn on daily backups with point-in-time recovery (PITR) at your provider, with at least 7 days of retention. That is the primary mechanism.
- **Logical backups** (portable, for long-term retention or moving provider):

  ```bash
  # Backup: custom format, compressed, includes the vector extension, langgraph schema and indexes.
  pg_dump "$DATABASE_URL_LIBPQ" --format=custom --no-owner --file="apa-$(date +%F).dump"

  # Restore into an EMPTY database (never over the live one), then point a staging app at it.
  createdb "$RESTORE_DB"
  pg_restore --dbname="$RESTORE_URL" --no-owner --exit-on-error "apa-YYYY-MM-DD.dump"
  ```

  `DATABASE_URL_LIBPQ` is `DATABASE_URL` without `+asyncpg`. The target server needs pgvector available.
- **Rehearsed locally** on the Docker stack: a dump streamed into `pg_restore` on a scratch database gave identical row counts (users, chunks, analyses), pgvector 0.8.7, schema revision `0006`, all 1536-dimension vectors and both HNSW indexes.
- **Restore drill:** at least quarterly, restore the latest backup into a scratch database, run `alembic current` and `GET /api/v1/health/ready` against a staging API pointed at it, and record the time it took.
- **Files** live in the bucket, not the database. Use bucket versioning or replication for them. A database restored to an earlier time may reference files deleted later; the app reports those as `FILE_MISSING` on download.
- **Redis** needs no backup: queued work is recovered from the database by the recovery crons; rate-limit counters are disposable.

## Monitoring and alerting

### Health

| Endpoint | Use |
|---|---|
| `GET /api/v1/health/live` | Liveness: restart the process if it fails |
| `GET /api/v1/health/ready` | Readiness and uptime checks: `ok`, `degraded` (Redis, worker, storage or vector index; still 200), `unavailable` (DB, schema or pgvector; 503) |

Point an external uptime monitor at `https://<app>/api/v1/health/ready` (through the frontend, so both are covered). Alert if it is not 200 for 2 minutes, and warn when `status` is `degraded`.

### Metrics (Prometheus)

Scrape `GET /metrics` on the API (and the worker's `WORKER_METRICS_PORT` where reachable) with `Authorization: Bearer $METRICS_TOKEN`.

| Metric | Labels | Source |
|---|---|---|
| `http_requests_total`, `http_request_duration_seconds` | method, route template, status | API |
| `unhandled_errors_total` | — | API |
| `llm_calls_total`, `llm_call_duration_seconds`, `llm_tokens_total` | model, outcome / kind | each process that calls the LLM (mostly the worker) |
| `worker_jobs_total`, `worker_job_duration_seconds` | function, outcome (`ok`, `error`, `retry`, `cancelled`) | worker |
| `worker_queue_depth`, `worker_heartbeat_ok` | — | read from Redis at scrape time (API and worker) |

Suggested alerts:

| Alert | Condition |
|---|---|
| API errors | `increase(unhandled_errors_total[5m]) > 0` |
| API 5xx rate | `sum(rate(http_requests_total{status=~"5.."}[5m])) / sum(rate(http_requests_total[5m])) > 0.02` |
| Latency | `histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[5m]))) > 1` |
| Worker down | `worker_heartbeat_ok == 0` for 2 minutes |
| Backlog | `worker_queue_depth > 50` for 10 minutes |
| Failing jobs | `sum(rate(worker_jobs_total{outcome="error"}[15m])) > 0` |
| AI provider failing | `sum(rate(llm_calls_total{outcome="error"}[10m])) / sum(rate(llm_calls_total[10m])) > 0.1` |
| Spend | `increase(llm_tokens_total[1d])` above your budget |

**Why the worker has its own endpoint:** extraction, analyses, interview evaluation and mail all run in the worker. Before Phase 10 its job and LLM activity was visible only in logs, so a failing provider or a growing backlog could not be alerted on. Now job outcomes and LLM calls are counted in the worker, and queue depth plus heartbeat are visible from the API even when no worker is running.

### Logs

JSON lines (`LOG_JSON=true`) on stdout. Fields to search on: `request_id` (also in `X-Request-ID` and error bodies), `job_id` and `job_try` (worker), `event` (`app_error`, `unhandled_error`, `llm_call`, `analysis_started`/`analysis_completed`, `ai_extraction_failed`, `embedding_call_failed`, `health_check_failed`, `database_connect_failed`). Passwords, tokens, cookies, API keys and prompt or document text are never logged.

### Error tracking

No third-party error tracker is built in: unhandled errors are logged with a traceback and counted in `unhandled_errors_total`. To add one (Sentry, etc.), initialise its SDK in `create_app` and the worker's `startup` behind an optional `*_DSN` variable, with request bodies, cookies and headers scrubbed.

## Real AI provider verification

The OpenAI and Gemini integrations are covered by contract tests (`backend/tests/unit/test_provider_contracts.py`): the production factories build the real SDK clients, which are pointed at a local stub server. They check the auth header, model, output-token cap, structured-output tool, embedding size, invalid-output rejection, retries on 429 and that auth errors never leak the key. **They do not prove the live services accept the requests.** Before launch, with real keys, for **each** provider you plan to support:

1. Smoke test (costs a few thousand tokens):

   ```bash
   cd backend
   LLM_PROVIDER=openai LLM_MODEL=gpt-4o-mini OPENAI_API_KEY=... \
   EMBEDDING_PROVIDER=openai EMBEDDING_MODEL=text-embedding-3-small EMBEDDING_DIM=1536 \
   uv run python -m scripts.provider_smoke
   ```

   Expect `RESULT: PASS`: an extraction with at least three required skills, token counts, and vectors of exactly `EMBEDDING_DIM`. For Gemini use `LLM_PROVIDER=gemini LLM_MODEL=gemini-3.5-flash GOOGLE_API_KEY=... EMBEDDING_PROVIDER=gemini EMBEDDING_MODEL=gemini-embedding-001 EMBEDDING_DIM=768`.
2. One full analysis on a staging stack with those settings: run `docker compose up` with the real-provider variables in `.env` (keep `ENV=development` there), then `uv run python scripts/acceptance.py --compose-dir ..`. All 30 checks must pass. Read one analysis in the UI: the narrative and interview feedback should read sensibly and cite the resume.
3. Record the outcome: date, provider, exact model names, `EMBEDDING_DIM`, `prompt_version` and `scoring_version` (shown in each analysis's `reproducibility`), smoke-test output and token usage. Re-run after any model change.
4. If the embedding model or size differs from the one used so far, re-embed ([EMBEDDINGS.md](EMBEDDINGS.md)) before going live.

## Go-live checklist

Each step is manual and needs an account or a decision; none of it has been done yet.

1. **Accounts:** GitHub repository (push this repo), Render, Vercel, an S3-compatible bucket, an SMTP provider with a verified sending domain, OpenAI and/or Google AI Studio with billing limits set.
2. **AI verification:** run [Real AI provider verification](#real-ai-provider-verification) and record the results.
3. **GitHub:** branch protection and the `production` environment ([setup](#one-time-setup)). Push to `main` through a pull request and confirm CI is green.
4. **Bucket:** private, encrypted, least-privilege key ([Object storage](#object-storage-s3-compatible)).
5. **Render:** apply the Blueprint and fill in every `sync: false` value; wait for both services; check `/api/v1/health/ready` on the API URL shows `ok` for database, schema, pgvector, redis, worker and storage.
6. **Vercel:** create the project (root `frontend`), set `BACKEND_URL` for Production, attach the domain. Set `FRONTEND_URL` and `CORS_ORIGINS` on Render to exactly that `https://` origin.
7. **Deploy:** add the environment secrets and variables in GitHub, then run **Deploy** from `main` (Actions → Deploy → Run workflow) and approve it. It must end with "public site and API are up".
8. **Live verification** (on the production URL, with a test account you delete afterwards): register; receive and open the verification email; upload a PDF resume; add a job description; run an analysis; open skill gaps, create a roadmap, generate questions, do one mock-interview answer; download a PDF report; delete the account and confirm the deletion email and that logging in fails. Also check: cookies in the browser are `__Secure-`, `Secure`, host-only; response headers include HSTS and the CSP; `/api/docs` is 404; `/metrics` on the API answers 401 without the token.
9. **Monitoring:** uptime monitor on `/api/v1/health/ready`, Prometheus (or your provider's scraper) with the token, the alerts above, log retention.
10. **Backups:** confirm automated backups and PITR are on; do a first restore drill.
11. **Legal and limits:** privacy policy covering uploaded resumes, AI processing by the chosen provider, retention (deleted accounts: data removed, anonymised audit rows kept); the PyMuPDF AGPL licence decision ([DOCUMENT_PROCESSING.md §9](DOCUMENT_PROCESSING.md#9-licensing-note)); provider spend limits.

## Rollback

- **Code:** redeploy the previous commit: Render → service → Deploys → previous deploy → *Rollback*, Vercel → Deployments → previous → *Promote to production*. Or run the Deploy workflow on the previous commit.
- **Database:** migrations are expand-only within a release, so the previous code runs against the newer schema. Do not downgrade production; ship a fix forward. For data damage, restore from PITR into a new database and switch `DATABASE_URL` after verification.
- **Embeddings:** switching back to the old model requires the old vectors; keep the old index until the new model has proven itself ([EMBEDDINGS.md](EMBEDDINGS.md)).

## Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Container exits at start with `Invalid environment configuration:` and a list | A required or unsafe setting | Fix each listed variable (values are never printed). `python -m app.cli check-config` with the same env shows the same list |
| `/health/ready` 503, `schema: outdated` or `missing` | Migrations didn't run | Run `alembic upgrade head` (pre-deploy/release step) and check its logs |
| `/health/ready` 503, `pgvector: missing` | Extension not installed or not permitted | `CREATE EXTENSION vector; CREATE EXTENSION citext;` as an admin, then migrate |
| `vector_index: missing` (degraded) | `EMBEDDING_DIM` changed without an index | `python -m app.cli ensure-vector-index --dim <dim>`, then `reembed` ([EMBEDDINGS.md](EMBEDDINGS.md)) |
| `worker: missing` (degraded), documents stay "processing" | Worker not running or can't reach Redis | Check worker logs and `REDIS_URL`; `worker_heartbeat_ok`; queue depth in `/metrics` |
| `TypeError: connect() got an unexpected keyword argument 'sslmode'` | Old build | Fixed in Phase 10 (migrations use the libpq DSN); redeploy |
| `prepared statement ... does not exist` / `DuplicatePreparedStatementError` | Transaction-mode pooler in front of Postgres | Use a direct or session-mode connection string |
| Login works but every write says `CSRF_FAILED` | CSRF cookie not readable or not sent: different domain for API and app, or `COOKIE_DOMAIN` mismatch | Serve the API through the frontend's `/api` rewrite; leave `COOKIE_DOMAIN` empty |
| Logged out immediately after login in production | Cookies refused: site not on https, or `COOKIE_SECURE=false` | Use https; keep `COOKIE_SECURE=true` |
| `/api/*` returns 404 or HTML from the frontend | `BACKEND_URL` was missing or wrong at **build** time | Fix it in the Vercel environment and redeploy (a rebuild is needed) |
| Everyone gets `RATE_LIMITED` on login or register | All traffic seen from the proxy's IP | Set `FORWARDED_ALLOW_IPS` ([Proxies](#proxies-and-client-ips)) |
| Emails not delivered | SMTP credentials, TLS mode, or unverified sending domain | Worker logs (`send_email` retries); provider dashboard; SPF/DKIM |
| Uploads fail with `STORAGE_UNAVAILABLE` | Bucket name, region, endpoint or key permissions | `/health/ready` `storage` component; check the IAM policy |
| Documents fail with `AI_EXTRACTION_FAILED`, `llm_calls_total{outcome="error"}` rising | Provider key, quota, model name or outage | Worker logs show the error *type* (`AuthenticationError`, `RateLimitError`, ...); check the provider dashboard; `retry` endpoints re-run failed documents |
| Analyses stay `pending` | Worker down or queue backlog | `worker_heartbeat_ok`, `worker_queue_depth`; recovery cron re-queues stalled work every 5 minutes |
| `/metrics` returns 401 | Missing or wrong bearer token | `Authorization: Bearer $METRICS_TOKEN` |
| Deploy workflow says "Deployment skipped" | Environment secrets or variables missing | Add the values listed in its warning |
| Deploy fails with `pre_deploy_failed` | A migration failed; the old version is still serving | Read the API's pre-deploy logs on Render, fix, redeploy |
