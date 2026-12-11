# API reference

The HTTP API of the AI Placement Analyzer backend (FastAPI). Machine-readable schema: `GET /api/openapi.json` and interactive docs at `/api/docs`, both served only when `ENV` is not `production`. The frontend's types are generated from that schema (`npm run gen:api`).

## Conventions

- **Base path** `/api/v1`. In production the browser calls it on the frontend's own origin (`https://<app>/api/v1/...`), and Next.js forwards it to the API, so cookies are first-party and CORS is not involved.
- **Authentication** is cookie-based. `POST /auth/login` sets three cookies (with `COOKIE_SECURE=true` they are `__Secure-`-prefixed and HTTPS-only):

  | Cookie | HttpOnly | SameSite | Path | Purpose |
  |---|---|---|---|---|
  | `access_token` | yes | Lax | `/api` | 15-minute JWT |
  | `refresh_token` | yes | Strict | `/api/v1/auth` | rotating refresh token, reuse detection |
  | `csrf_token` | no | Lax | `/` | echoed back in `X-CSRF-Token` |

  Full flow (refresh, rotation, logout, errors): [AUTH.md](AUTH.md).
- **CSRF.** Every `POST`, `PUT`, `PATCH` and `DELETE` from a logged-in client must send `X-CSRF-Token` equal to the `csrf_token` cookie. Without it the API answers `403 CSRF_FAILED`.
- **Verified email.** Signing in works before verification, but document and AI features answer `403 EMAIL_NOT_VERIFIED` until the email is verified.
- **Ownership.** Every query filters by the signed-in user in SQL. Another user's resource answers **404**, never 403, so its existence does not leak. Malformed IDs answer 422 before any database access.
- **Asynchronous work** answers `202 Accepted`: uploads, job descriptions and analyses are processed by the worker. Poll the resource until its `processing.status` (documents) or `status` (analyses) is final.
- **Idempotency.** `POST /analyses` takes an `Idempotency-Key` header. Repeating a request with the same key returns the same analysis; reusing a key with a different body answers `409 IDEMPOTENCY_KEY_REUSED`. A completed analysis of the same inputs is returned with `200` and `reused: true` unless `force: true`.
- **Pagination.** Lists accept `page` and `page_size` and return `{ "items": [...], "page": 1, "page_size": 20, "total": 57 }`.
- **Request IDs.** Every response carries `X-Request-ID` (an incoming safe value is kept). Quote it when reporting a problem: the same ID is on every log line of that request.
- **Files.** Downloads and reports are always `Content-Disposition: attachment`, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`.

## Errors

Every error has the same shape and never contains stack traces, SQL, provider messages or submitted values:

```json
{ "error": { "code": "DOCUMENT_IN_USE", "message": "This resume is used by analyses. Delete those analyses first.", "details": {}, "request_id": "8f1c..." } }
```

`code` is stable and safe to branch on. `details` may hold `fields` (validation errors per field) or `retry_after_seconds` (rate limits; also sent as `Retry-After`).

Codes by area (the HTTP status of each endpoint's errors is listed in the OpenAPI schema; upload codes are explained in [DOCUMENT_PROCESSING.md](DOCUMENT_PROCESSING.md), auth codes in [AUTH.md](AUTH.md)):

| Area | Codes |
|---|---|
| Request | `VALIDATION_ERROR` (422, with `details.fields`), `BAD_REQUEST`, `NOT_FOUND` (404: missing or not yours), `METHOD_NOT_ALLOWED`, `PAYLOAD_TOO_LARGE`, `CONFLICT`, `IDEMPOTENCY_KEY_REUSED` |
| Authentication (401) | `NOT_AUTHENTICATED`, `INVALID_CREDENTIALS`, `ACCESS_TOKEN_EXPIRED`, `INVALID_TOKEN`, `SESSION_EXPIRED`, `SESSION_REVOKED`, `REFRESH_TOKEN_REUSED`, `TOKEN_ROTATED`, `UNAUTHORIZED` |
| Authorization (403) | `CSRF_FAILED`, `EMAIL_NOT_VERIFIED`, `FORBIDDEN` |
| Account | `WEAK_PASSWORD`, `INVALID_CURRENT_PASSWORD`, `INVALID_OR_EXPIRED_TOKEN` |
| Uploads | `EMPTY_FILE`, `FILE_TOO_LARGE` (413), `UNSUPPORTED_FILE_TYPE` and `FILE_TYPE_MISMATCH` (415), `DOCUMENT_ENCRYPTED`, `DOCUMENT_CORRUPTED`, `DOCUMENT_TOO_LONG`, `DUPLICATE_DOCUMENT` (409) |
| Document state (409) | `DOCUMENT_NOT_READY`, `DOCUMENT_IN_USE`, `DOCUMENT_NOT_RETRYABLE` |
| Analyses and practice (409) | `ANALYSIS_IN_PROGRESS`, `ANALYSIS_NOT_RETRYABLE`, `DUPLICATE_MILESTONE`, `NO_QUESTIONS_AVAILABLE`, `SESSION_NOT_ACTIVE`, `NOT_CURRENT_QUESTION`, `ANSWER_ALREADY_SUBMITTED`, `EVALUATION_NOT_RETRYABLE` |
| Limits | `RATE_LIMITED` (429, `Retry-After`) |
| Dependencies (503, `Retry-After`) | `DATABASE_UNAVAILABLE`, `QUEUE_UNAVAILABLE`, `STORAGE_UNAVAILABLE`, `SERVICE_UNAVAILABLE`, `AI_UNAVAILABLE` |
| Server | `INTERNAL_ERROR` (500, logged with the request ID), `REPORT_FAILED` |

Processing failures are reported on the document itself (`processing.error_code`): `OCR_REQUIRED`, `NO_TEXT_FOUND`, `AI_EXTRACTION_FAILED`, `PROCESSING_FAILED`, `FILE_MISSING`.

## Rate limits

Limits are enforced in Redis (with a bounded in-process fallback while Redis is down; see `RATE_LIMIT_REDIS_FAILURE_MODE`). A refused request gets `429 RATE_LIMITED` with `Retry-After`.

| Policy | Limit |
|---|---|
| Login per IP · failed logins per email | 30 / 15 min · `LOGIN_MAX_FAILURES_PER_EMAIL` per `LOGIN_FAILURE_WINDOW_MINUTES` (lockout) |
| Register per IP | 10 / hour |
| Forgot password per IP · per email | 10 / 15 min · 3 / hour |
| Resend verification | 3 / hour |
| Token endpoints per IP · refresh per IP | 20 / 15 min · 120 / min |
| Sensitive account actions per user | 5 / 15 min |
| Uploads · job descriptions · retries · re-index per user | 30 · 60 · 30 · 30 per hour |
| Downloads per user | 300 / hour |
| Search · analyses · roadmaps · question generation · interview sessions · answers · reports per user | `SEARCH_REQUESTS_PER_HOUR`, `ANALYSIS_REQUESTS_PER_HOUR`, `ROADMAP_REQUESTS_PER_HOUR`, `QUESTION_GENERATIONS_PER_HOUR`, `INTERVIEW_SESSIONS_PER_HOUR`, `INTERVIEW_ANSWERS_PER_HOUR`, `REPORT_GENERATIONS_PER_HOUR` |

Per-IP limits need the real client IP: behind a proxy, set `FORWARDED_ALLOW_IPS` ([DEPLOYMENT.md](DEPLOYMENT.md#proxies-and-client-ips)).

## Endpoints

| Method | Path | Notes |
|---|---|---|
| POST | /auth/register | 202 with the same message whether or not the email exists; sends a verification email (or an "account exists" notice); does not log in; rate limited |
| POST | /auth/login | Sets `access_token` (15 min, path `/api`), `refresh_token` (path `/api/v1/auth`, SameSite=Strict) and `csrf_token` cookies; per-IP limit plus per-email lockout |
| POST | /auth/refresh | Rotation and reuse detection; new cookies |
| POST | /auth/logout · /auth/logout-all | Revokes this session or every session, and clears cookies |
| POST | /auth/verify-email · /auth/resend-verification | Single-use 24 h token |
| POST | /auth/forgot-password | Always 202 |
| POST | /auth/reset-password | Single-use 30 min token; revokes all sessions |
| GET/PATCH | /users/me | Profile and theme |
| POST | /users/me/change-password | Requires the current password; revokes other sessions and reissues this one |
| DELETE | /users/me | Requires the password; deletes the account, all documents and embeddings, and every stored file (via the deletion outbox) |
| GET | /users/me/sessions | Active sessions (device, IP, start and last activity), the current one marked (Phase 8) |
| DELETE | /users/me/sessions/{id} | Signs out another session immediately; 400 for the current one (use logout), 404 if not yours |
| POST | /resumes | multipart `file` (+ optional `title`); **202** with the new version in `uploaded`/`pending`; processing continues in the worker; 409 `DUPLICATE_DOCUMENT` on an identical file; 413/415/422 with a specific code on bad files |
| POST | /resumes/{id}/versions | multipart; adds a version and makes it current |
| GET | /resumes | Paginated, with the current version's processing state |
| GET / PATCH / DELETE | /resumes/{id} | With versions · rename · delete (all versions and files; 409 `DOCUMENT_IN_USE` if analyses depend on it) |
| GET | /resumes/{id}/versions/{vid} | Processing state, sections, verified extraction, page map; `?include_text=true` adds the normalized text |
| GET | /resumes/{id}/versions/{vid}/file | Original file, owner only, always `attachment`, `no-store`, `nosniff`, sandbox CSP |
| POST | /resumes/{id}/versions/{vid}/retry | Only from a retryable `failed` state |
| DELETE | /resumes/{id}/versions/{vid} | 409 if it is the only version |
| POST | /jobs | JSON paste `{text, title?, company_name?}`; 202 |
| POST | /jobs/upload | multipart PDF/DOCX; 202 |
| GET | /jobs · /jobs/{id} | `?q=` filters by title or company; detail includes requirements with evidence |
| PATCH | /jobs/{id} | Title, company, location, experience level |
| PUT | /jobs/{id}/requirements | Review/edit after extraction: replaces the list; edited rows become `user_edited`, new ones `user_added`, omitted ones are soft-deleted; bumps `requirements_revision`; 409 `DOCUMENT_NOT_READY` before completion |
| POST | /jobs/{id}/retry · GET /jobs/{id}/file · DELETE /jobs/{id} | As for resumes |
| POST | /analyses | `{resume_version_id, job_description_id, force?}` plus `Idempotency-Key` header; 202 `{id, status}`; 200 with the existing analysis if the same input was already completed |
| GET | /analyses | Paginated; filter by status. Each item includes `documents` (resume title and version, job title, company), joined with owner-scoped SQL |
| GET | /analyses/{id} | Status, progress step, and full results when completed |
| POST | /analyses/{id}/retry | Only from `failed`; resumes from the checkpoint |
| POST | /analyses/{id}/rerun | A fresh analysis of the same documents |
| GET | /analyses/compare?ids= | 2 to 5 completed analyses side by side |
| DELETE | /analyses/{id} | 409 while processing |
| GET | /analyses/{id}/report | `format=md\|json\|pdf`; PDF includes gaps, roadmap and practice questions |
| GET | /analyses/{id}/skill-gaps | Gaps grouped by type with job evidence, current resume evidence, official-doc resources, project ideas and estimated hours |
| GET | /analyses/{id}/skill-gaps/report | Skill-gap PDF |
| POST | /roadmaps | `{analysis_id, title?}`; 201, or 200 with the existing roadmap for that analysis |
| GET | /roadmaps · /roadmaps/{id} | With per-level progress and remaining estimated hours |
| POST | /roadmaps/{id}/milestones | Add your own; 409 `DUPLICATE_MILESTONE` |
| PATCH / DELETE | /roadmaps/{id}/milestones/{mid} | Complete, reopen, rename, notes, hours |
| GET / DELETE | /roadmaps/{id}/report · /roadmaps/{id} | PDF · delete |
| GET | /interviews/categories | The 19 categories |
| POST | /interviews/questions/generate | `{analysis_id, categories?, difficulty?, count}`; 201 with `created`, `sources`, `degraded` |
| GET | /interviews/questions | Filter by analysis, categories, difficulty, saved, completed, text; paginated with counts |
| PATCH / DELETE | /interviews/questions/{id} | `is_saved`, `is_completed` · remove |
| POST | /interviews/sessions | `{analysis_id?, target_role?, category?, difficulty, duration_minutes}`; first question |
| GET | /interviews/sessions · /sessions/{id} | History (filter by status, category) · current question, answers, feedback, summary |
| POST | /interviews/sessions/{id}/responses/{rid}/answer · /skip · /retry-evaluation | One question at a time; 409 on any out-of-order transition |
| POST | /interviews/sessions/{id}/finish | Ends now; unanswered questions are not scored |
| GET | /interviews/sessions/compare?ids= · /interviews/analytics | 2–5 completed sessions · progress over time |
| GET / DELETE | /interviews/sessions/{id}/report · /interviews/sessions/{id} | PDF · delete |
| GET | /dashboard/summary | Counts, average score, recent analyses, and activity, all computed from real rows (Phase 8) |
| GET | /health/live · /health/ready | Liveness (process only) · readiness: DB, schema revision, pgvector, vector index, Redis, worker heartbeat, storage. 503 only when a required part fails |

## Operational endpoints (not under `/api`, never proxied by the frontend)

| Method | Path | Notes |
|---|---|---|
| GET | `/metrics` (API process) | Prometheus text. With `METRICS_TOKEN` set (required in production) send `Authorization: Bearer <token>`; otherwise 401. Disabled with `METRICS_ENABLED=false` |
| GET | `/metrics` on `WORKER_METRICS_PORT` (worker process) | Same format and token. Off unless `WORKER_METRICS_PORT` is set |

Metric names and alerting: [DEPLOYMENT.md](DEPLOYMENT.md#monitoring-and-alerting).

## Examples

```bash
# Local development (docs enabled). httpie or curl; cookies kept in a jar.
curl -c jar.txt -b jar.txt -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"<your password>"}' localhost:8000/api/v1/auth/login
CSRF=$(awk '$6 ~ /csrf_token$/ {print $7}' jar.txt)
curl -b jar.txt -H "X-CSRF-Token: $CSRF" -F file=@resume.pdf localhost:8000/api/v1/resumes
curl -b jar.txt -H "X-CSRF-Token: $CSRF" -H "Idempotency-Key: $(uuidgen)" -H 'Content-Type: application/json' \
  -d '{"resume_version_id":"<version id>","job_description_id":"<job id>"}' localhost:8000/api/v1/analyses
```

curl will not send `Secure` cookies over plain `http://localhost`; set `COOKIE_SECURE=false` in a local `.env` for curl sessions, or use a browser (which accepts them on localhost). Production always uses `COOKIE_SECURE=true`.
