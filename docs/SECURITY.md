# Security

How the system protects accounts and documents, the results of the Phase 9 audit (2026-12-11), and the deployment controls added in Phase 10. Auth details are in [AUTH.md](AUTH.md); upload handling is in [DOCUMENT_PROCESSING.md](DOCUMENT_PROCESSING.md).

## Threat model in one paragraph

Users upload untrusted files and text, and AI providers return untrusted output. The assets are each user's documents, analyses and account. The main risks are: one user reaching another's data; session theft or forgery (XSS, CSRF); malicious files (parser exploits, zip bombs, path tricks); prompt injection that changes results or leaks other data; secrets leaking through logs, errors or the frontend; and cost abuse of paid AI calls.

## Controls and audit results

Each row was checked during the audit by reading the code and running the tests or a live check named in the right-hand column.

| Area | Control | How it was verified |
|---|---|---|
| Authentication | Argon2id hashing, 15-minute access JWT, rotating refresh tokens with reuse detection (reuse revokes the session), a session checked in the DB on every call, lockout and rate limits, enumeration-resistant responses | `tests/integration/test_auth*.py`; e2e login, logout and deletion |
| CSRF | Session-bound double-submit token on every unsafe method; refresh/logout use a `SameSite=Strict` cookie scoped to `/api/v1/auth` | Auth integration tests; the frontend client test asserts the header is sent only on unsafe methods |
| XSS | React escaping only; no `dangerouslySetInnerHTML` anywhere (`grep` clean); links from the API pass `safeHref` (http/https only); downloads are saved, never rendered; PDF reports escape all text before ReportLab markup | `src/components/analyses/shared.test.ts`; report tests |
| Content Security Policy | Pages: `default-src 'self'`, `script-src 'self' 'unsafe-inline'`, `connect-src 'self'`, `frame-ancestors 'none'`, `object-src 'none'`. API: `default-src 'none'; frame-ancestors 'none'`. Also nosniff, `X-Frame-Options: DENY`, Referrer-Policy, Permissions-Policy (camera and location off; microphone only for our own pages, for spoken interview answers), COOP; HSTS in production | `curl -I` against both servers; `tests/unit/test_observability.py` |
| SQL injection | SQLAlchemy bound parameters only. The one `text()` with an f-string interpolates a constant table name from a fixed tuple, never input | `grep` review of `text(` and `execute(` |
| Uploads | Content sniffing (magic bytes), PDF/DOCX structure checks, size and page limits, DOCX zip-bomb ratio, encrypted/corrupt rejection, generated storage keys (the user's filename is never a path) | Document validation unit tests with hostile fixtures |
| Path traversal | Local storage resolves `root / key` and refuses anything outside the root; keys are validated | `tests/unit/test_storage.py` |
| SSRF | The backend never fetches a URL from user input or LLM output. Outbound calls go only to configured AI providers, SMTP and S3 | `grep` for HTTP clients in `app/` |
| CORS | Exact origins from `CORS_ORIGINS`; `*` refused in production; credentials only for listed origins | Config tests |
| Rate limits | Per-IP and per-user limits on auth and every AI-backed action, in Redis with a local fallback if Redis is down | Rate-limit tests; live check with Redis stopped |
| Secrets | Settings validated at startup and never printed; production refuses example secrets, fake providers and insecure cookies; no `NEXT_PUBLIC_` variables; only `.env.example` is tracked | Tracked-file secret scan (no keys found); config tests |
| Cross-user access | Composite `(id, user_id)` foreign keys in the schema; every query filters by owner in SQL, including vector search and the new dashboard, sessions and analysis-list joins; other users' IDs return 404 | Isolation tests per feature; `test_dashboard_and_sessions.py` |
| Prompt injection | Document text is wrapped and labelled as data in prompts; model output is schema-validated; evidence quotes must exist verbatim in the document; the score never depends on model output | Injection tests in extraction, analysis and interview suites |
| LLM leakage | Errors carry codes and safe messages only; provider messages and prompts are never logged (telemetry logs model, latency, tokens and error *type*) | `tests/unit/test_observability.py` asserts prompts and outputs don't reach logs |
| Storage and deletion | Document and account deletion remove rows, chunks, checkpoints and files (through a transactional outbox, retried until done). Audit rows are kept without the user link | Deletion integration tests; e2e account deletion followed by a refused login |

## Dependency audit

- `npm audit` (frontend, all dependencies): **0 vulnerabilities**.
- `pip-audit` (backend lockfile): **4 advisories in `orjson` 3.13.0** (PYSEC-2026-4403/4404/4405/4406: hash-collision key confusion in `loads`, buffer overflows in `dumps` for crafted lists, use-after-free with released memoryviews). No fixed release exists yet (3.13.0 is the latest).
  - **Exposure:** `orjson` is a transitive dependency of `langsmith`, `langgraph-sdk` and `langgraph-checkpoint-postgres`. Application code never imports it. The Postgres checkpointer path we use does not call it. `langsmith` only serialises with it when LangSmith tracing is enabled, which this project does not configure. `langgraph-sdk` is a client we don't use.
  - **Decision:** accepted and tracked. Upgrade as soon as a fixed `orjson` is published, and don't enable LangSmith tracing until then. CI runs `pip-audit` with exactly these four IDs ignored, so any new advisory fails the build.

## Deployment and supply chain (Phase 10)

- **Images.** Multi-stage builds pinned by digest. The runtime contains no compilers, dev dependencies, tests or `.env` files, and runs as a non-root user (`app`, uid 10001; `node` for the frontend) over read-only application files. `.dockerignore` excludes `.env*`, keys and certificates. The backend image defaults to `ENV=production`, so it refuses to start with fake providers or example secrets; CI checks this on every build.
- **Secrets.** Production secrets live only in the hosting platforms (Render environment group, Vercel project) and in a protected GitHub `production` environment. `render.yaml` generates `JWT_SECRET_KEY` and `METRICS_TOKEN` and leaves every other credential `sync: false`, so none is in the repository. CI uses no real secrets: its e2e job writes a random throwaway signing key that is never printed. Startup errors name the bad setting, never its value.
- **Deploys.** Only from `main`, only after CI passes, through a protected environment that can require reviewer approval. The workflow checks out the exact tested commit and skips with a warning if credentials are missing, rather than failing over to placeholders. Third-party actions are pinned to full commit SHAs, and workflow tokens are read-only by default.
- **Dependencies.** Dependabot proposes weekly updates for Actions, Python, npm and base images. CI fails on any new `pip-audit` advisory and on high-severity runtime `npm audit` findings.
- **Metrics.** API and worker `/metrics` endpoints require `METRICS_TOKEN` in production (constant-time comparison). They live outside `/api`, so the frontend never proxies them.
- **Database.** The app's role needs no superuser rights after `CREATE EXTENSION vector`. Migrations are additive (expand/contract) and run as a pre-deploy step; the acceptance script refuses any non-local host. See [DEPLOYMENT.md](DEPLOYMENT.md).

## Remaining risks and limits

- `script-src 'unsafe-inline'` is needed by Next.js's inline streaming payload without nonces. The real XSS defence is that no untrusted text is ever rendered as HTML.
- The offline extractor (`LLM_PROVIDER=fake`) is heuristic; it can treat unusual phrases as skills. It is for development and tests, and production refuses it.
- Gemini has been used with a real key on the live demo; OpenAI has not. The real client code for both is contract-tested against a local stub (structured output, invalid output, retries, auth errors with no key leak, embedding sizes). The manual check in [DEPLOYMENT.md](DEPLOYMENT.md#real-ai-provider-verification) must pass before going live with a new provider or model.
- `FORWARDED_ALLOW_IPS=*` (needed on platforms such as Render, where only the platform proxy can reach the container) trusts `X-Forwarded-For` from that proxy. If the platform appends rather than replaces the header, a client could choose its own per-IP rate-limit bucket. Per-account lockout and per-user limits still apply. See [DEPLOYMENT.md](DEPLOYMENT.md#proxies-and-client-ips).
- The worker serves `/metrics` only when `WORKER_METRICS_PORT` is set and the platform can reach it (a Render background worker cannot be scraped). There, job logs (each line carries `job_id`) and the API's queue gauges are the signal.
- Only the free demo setup is live (Vercel, Render, Neon). The full production setup in `render.yaml`, with managed Redis and object storage, is documented but not yet verified on the real services.

## Reporting a vulnerability

Email the maintainer rather than opening a public issue. Include steps to reproduce, and do not access other users' data while testing.
