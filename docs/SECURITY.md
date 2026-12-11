# Security

How the system protects accounts and documents, and the results of the Phase 9 audit (2026-12-11). Auth details are in [AUTH.md](AUTH.md); upload handling is in [DOCUMENT_PROCESSING.md](DOCUMENT_PROCESSING.md).

## Threat model in one paragraph

Users upload untrusted files and text, and AI providers return untrusted output. The assets are each user's documents, analyses and account. The main risks are: one user reaching another's data; session theft or forgery (XSS, CSRF); malicious files (parser exploits, zip bombs, path tricks); prompt injection that changes results or leaks other data; secrets leaking through logs, errors or the frontend; and cost abuse of paid AI calls.

## Controls and audit results

Each row was checked during the audit by reading the code and running the tests or a live check named in the right-hand column.

| Area | Control | How it was verified |
|---|---|---|
| Authentication | Argon2id hashing, 15-minute access JWT, rotating refresh tokens with reuse detection (reuse revokes the session), a session checked in the DB on every call, lockout and rate limits, enumeration-resistant responses | `tests/integration/test_auth*.py`; e2e login, logout and deletion |
| CSRF | Session-bound double-submit token on every unsafe method; refresh/logout use a `SameSite=Strict` cookie scoped to `/api/v1/auth` | Auth integration tests; the frontend client test asserts the header is sent only on unsafe methods |
| XSS | React escaping only; no `dangerouslySetInnerHTML` anywhere (`grep` clean); links from the API pass `safeHref` (http/https only); downloads are saved, never rendered; PDF reports escape all text before ReportLab markup | `src/components/analyses/shared.test.ts`; report tests |
| Content Security Policy | Pages: `default-src 'self'`, `script-src 'self' 'unsafe-inline'`, `connect-src 'self'`, `frame-ancestors 'none'`, `object-src 'none'`. API: `default-src 'none'; frame-ancestors 'none'`. Also nosniff, `X-Frame-Options: DENY`, Referrer-Policy, Permissions-Policy, COOP; HSTS in production | `curl -I` against both servers; `tests/unit/test_observability.py` |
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

## Remaining risks and limits

- `script-src 'unsafe-inline'` is needed by Next.js's inline streaming payload without nonces. The real XSS defence is that no untrusted text is ever rendered as HTML.
- The offline extractor (`LLM_PROVIDER=fake`) is heuristic; it can treat unusual phrases as skills. It is for development and tests, and production refuses it.
- Live AI providers (OpenAI, Gemini) have not been exercised in this environment: the provider wrappers, timeouts, output caps and telemetry are covered by tests with fake models only.
- Metrics are exposed by the API process only. Worker activity is observable through logs (each line carries `job_id`), not Prometheus.

## Reporting a vulnerability

Email the maintainer rather than opening a public issue. Include steps to reproduce, and do not access other users' data while testing.
