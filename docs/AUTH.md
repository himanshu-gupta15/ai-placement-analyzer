# Authentication

How sign-in works, what the frontend must do, and which threats each mechanism addresses. Code: `app/services/auth.py` (logic), `app/core/security.py` (crypto), `app/api/cookies.py` (cookies), `app/api/v1/auth.py` and `users.py` (routes).

## Model in one paragraph

A login creates a **session**: a family of opaque refresh tokens that share a `family_id` (the session ID, `sid`). The browser holds three cookies. A 15-minute **access JWT** authenticates API calls, and each call also checks in the database that the session is still active, so logout, a password change and account deletion take effect immediately rather than when the JWT expires. A 14-day **refresh token** is rotated on every use, and reusing an old one revokes the whole session. A **CSRF token** bound to the session is echoed in a header on every state-changing request. A session cannot be extended beyond 30 days after login.

## Cookies

| Cookie (`COOKIE_SECURE=true`) | HttpOnly | SameSite | Path | Lifetime | Purpose |
|---|---|---|---|---|---|
| `__Secure-access_token` | yes | Lax | `/api` | 15 min | HS256 JWT: `sub` user, `sid` session, `ver` auth version, `iss`, `aud`, `exp`, `jti` |
| `__Secure-refresh_token` | yes | **Strict** | `/api/v1/auth` | until the session expires | Opaque, 256-bit. Only its SHA-256 is stored |
| `__Secure-csrf_token` | **no** | Lax | `/` | until the session expires | `<nonce>.<HMAC(sid, nonce)>`; JavaScript reads it |

- Tokens are never in a response body. The login, refresh and change-password responses return `{ user, access_token_expires_at, session_expires_at }`.
- With `COOKIE_SECURE=false` (plain-HTTP local development only; production refuses it), the cookies lose `Secure` and the `__Secure-` prefix.
- `COOKIE_DOMAIN` is unset by default (host-only cookies). Set it only if the API and frontend are on sibling subdomains.

## Endpoints

All paths are under `/api/v1`. Bodies are JSON. Unknown fields are rejected (`422 VALIDATION_ERROR`), so a client cannot set fields like `is_verified`.

| Method & path | Auth | CSRF | Success | Notes |
|---|---|---|---|---|
| `POST /auth/register` `{email, password, full_name}` | - | - | 202 message | Same response whether or not the email exists. Existing owners get an "Someone tried to sign up" email. Does **not** log in. 10/h per IP |
| `POST /auth/login` `{email, password}` | - | - | 200 session + cookies | 30 per 15 min per IP. Lockout after `LOGIN_MAX_FAILURES_PER_EMAIL` failures in `LOGIN_FAILURE_WINDOW_MINUTES` |
| `POST /auth/refresh` | refresh cookie | - | 200 session + new cookies | Rotation, see below. 120/min per IP |
| `POST /auth/logout` | refresh cookie (optional) | - | 204, cookies cleared | Idempotent; revokes this session |
| `POST /auth/logout-all` | ✓ | ✓ | 204, cookies cleared | Revokes every session; bumps `auth_version` |
| `POST /auth/verify-email` `{token}` | - | - | 200 message | Single use, 24 h (`EMAIL_VERIFICATION_TTL_HOURS`). Works without being logged in |
| `POST /auth/resend-verification` | ✓ | ✓ | 202 message | Invalidates earlier links. 3/h per user |
| `POST /auth/forgot-password` `{email}` | - | - | 202 message | Always the same response. 10 per 15 min per IP, 3/h per email |
| `POST /auth/reset-password` `{token, new_password}` | - | - | 200 message | Single use, 30 min. Revokes **all** sessions; the user must log in again |
| `GET /users/me` | ✓ | - | 200 user | |
| `PATCH /users/me` `{full_name?, theme_preference?}` | ✓ | ✓ | 200 user | |
| `POST /users/me/change-password` `{current_password, new_password}` | ✓ | ✓ | 200 session + new cookies | Other sessions are revoked; this browser gets a fresh session. 5 per 15 min per user |
| `DELETE /users/me` `{password}` | ✓ | ✓ | 204, cookies cleared | Hard delete (cascades to all user data); confirmation email; audit row kept without the user FK |

Why login, refresh and logout need no CSRF header:
- **Refresh and logout** act only through the `SameSite=Strict` refresh cookie, which a cross-site request never carries.
- **Login and register** accept only `application/json`, which an HTML form cannot send. A cross-site `fetch` with JSON needs a CORS preflight, and CORS allows only `CORS_ORIGINS`.

`require_verified` (`VerifiedAuthDep`) returns `403 EMAIL_NOT_VERIFIED` for unverified accounts. From Phase 4 it guards uploads and analyses. An unverified user can still sign in, edit their profile and resend the verification email.

## Frontend contract

1. **Send credentials.** Use `fetch(url, { credentials: "include" })`. The frontend never touches the access or refresh tokens.
2. **CSRF.** On `POST`/`PUT`/`PATCH`/`DELETE`, read the CSRF cookie (`__Secure-csrf_token`) and send it as `X-CSRF-Token`. A missing or wrong token returns `403 CSRF_FAILED`. After login, refresh and change-password the value changes, so always read it from the cookie and never cache it.
3. **Expired access token** (`401 ACCESS_TOKEN_EXPIRED`): call `POST /auth/refresh` once, then retry the original request once. Make refresh **single-flight**: concurrent 401s wait for one shared refresh promise.
4. **Another tab refreshed first** (`401 TOKEN_ROTATED`): the browser already holds new cookies, so simply retry.
5. **Session over:** these codes mean go to `/login`. The server has already cleared the cookies.

   | Code | Meaning |
   |---|---|
   | `SESSION_EXPIRED` | The session expired |
   | `SESSION_REVOKED` | The user logged out, changed their password, or the account was deleted |
   | `REFRESH_TOKEN_REUSED` | Theft was detected and the session was ended; show a security notice |
   | `INVALID_TOKEN` | The token was invalid |
   | `NOT_AUTHENTICATED` | No session |
6. **Rate limits:** `429 RATE_LIMITED` comes with a `Retry-After` header in seconds.

### Error codes

| Status | Code | When |
|---|---|---|
| 401 | `NOT_AUTHENTICATED` | No or unusable access cookie |
| 401 | `INVALID_CREDENTIALS` | Wrong email **or** password; deliberately identical for both |
| 401 | `ACCESS_TOKEN_EXPIRED` | Refresh and retry |
| 401 | `TOKEN_ROTATED` | Retry; another request just rotated the refresh token |
| 401 | `INVALID_TOKEN` | Malformed or forged token, or the user changed |
| 401 | `SESSION_EXPIRED` / `SESSION_REVOKED` / `REFRESH_TOKEN_REUSED` | Log in again |
| 403 | `CSRF_FAILED` | Missing or mismatched `X-CSRF-Token` |
| 403 | `EMAIL_NOT_VERIFIED` | Feature needs a verified email |
| 400 | `INVALID_OR_EXPIRED_TOKEN` | Verification or reset token is unknown, used or expired (all three look the same) |
| 400 | `INVALID_CURRENT_PASSWORD` | Change password or delete account: wrong password |
| 422 | `WEAK_PASSWORD` | `details.reasons` lists the problems; the password is never echoed |
| 429 | `RATE_LIMITED` | See `Retry-After` |

## Refresh rotation and reuse detection

1. The presented token is looked up by hash, then locked with `SELECT … FOR UPDATE`, so two concurrent refreshes of the same token serialize.
2. If the token is active, a new token is issued in the same family, and the old one is marked `revoked_at` with `replaced_by_id` pointing to the new token.
3. If the token was **rotated within the last `REFRESH_REUSE_GRACE_SECONDS` (10 s)**, the server answers `TOKEN_ROTATED` and issues no tokens. This covers two tabs racing.
4. If the token was **rotated longer ago**, it has been copied. The whole family is revoked in a separate transaction, so the revocation survives the error response. The event is audited (`auth.refresh.reuse_detected`) and the server answers `REFRESH_TOKEN_REUSED`. The attacker and the legitimate user are both logged out, and the user logs in again.
5. If the token was revoked by logout or a password change, the server answers `SESSION_REVOKED`.
6. Each refresh token expires after `REFRESH_TOKEN_TTL_DAYS`, and no token outlives `session_started_at + SESSION_MAX_AGE_DAYS`.

Revocation is immediate for access tokens too. Every authenticated request checks:
- that the session (`sid`) still has an unrevoked, unexpired refresh token;
- that `ver` equals `users.auth_version`, which is bumped by password reset or change and by logout-all.

## Passwords

- **Hashing:** Argon2id via `argon2-cffi`. Cost is set by `ARGON2_TIME_COST`, `ARGON2_MEMORY_COST_KIB` and `ARGON2_PARALLELISM`. Hashing runs in a worker thread so it never blocks the event loop. Hashes are upgraded transparently on login when the parameters change.
- **Normalization:** input is normalized with Unicode NFKC first, so the same password typed on different keyboards matches.
- **Policy (NIST 800-63B style):** no composition rules. Passwords must be:
  - 10 to 128 characters;
  - not only spaces, and not a single repeated character or very low variety;
  - not on the common-password list (`app/core/common_passwords.txt`);
  - free of obvious keyboard or alphabet sequences;
  - free of the user's email local part or name parts.

## Threats and mitigations

| Threat | Mitigation | Test |
|---|---|---|
| Brute force on one account | Per-email failure counter in Redis (hashed key). At the limit, even the right password gets 429 until the window passes. A successful login resets it | `test_brute_force_lockout_*`, `test_successful_login_resets_failure_counter` |
| Password spraying / credential stuffing | Per-IP limit on login | `test_login_rate_limited_per_ip` |
| User enumeration | These all look the same whether or not the account exists: register, forgot-password, the login error, and the lockout. Unknown emails still verify against a dummy Argon2 hash, so timing matches | `test_duplicate_registration_*`, `test_wrong_password_and_unknown_email_look_identical`, `test_lockout_applies_to_unknown_emails_too`, forgot-password tests |
| Stolen refresh token | Rotation, reuse detection and family revocation; `SameSite=Strict`; a narrow path | `test_auth_sessions.py` |
| Stolen access token | 15-minute lifetime; the session is checked in the DB on each request; `HttpOnly` | session revocation tests |
| XSS reading tokens | Access and refresh cookies are `HttpOnly`. Email templates HTML-escape user content | cookie and template tests |
| CSRF | `SameSite`, plus the double-submit token HMAC-bound to the session (a token from another session or user fails), plus JSON-only bodies | CSRF tests in `test_auth_sessions.py` |
| Token forgery / `alg=none` | The algorithm is pinned to HS256. `iss`, `aud`, `typ`, `sub`, `sid` and `ver` are required and type-checked | `test_malformed_claims_rejected` |
| Reset or verification token theft or replay | 256-bit tokens, stored only as hashes, single use (atomic `UPDATE … RETURNING`), short expiry, and older tokens invalidated when a new one is issued | `test_auth_account.py` |
| Cross-user access | Every query is scoped by the authenticated user's ID; DB-level composite FKs | cross-user tests |
| Secrets in logs | structlog redaction of passwords, tokens, cookies and secrets. Email bodies are never logged | `test_passwords_and_tokens_are_never_logged`; the Docker check found 0 secrets in container logs |
| Insecure production config | Startup refuses to run in production if any of these hold: `COOKIE_SECURE=false`, `RATE_LIMIT_ENABLED=false`, a placeholder or short `JWT_SECRET_KEY`, a non-https `FRONTEND_URL`, or SMTP without TLS | `test_production_requires_secure_auth_settings` |

### When Redis is unavailable

Rate limits and lockout never silently switch off. `RATE_LIMIT_REDIS_FAILURE_MODE` decides what happens, and every fallback decision is logged as `rate_limiter_unavailable` (readiness also reports `degraded`):

| Mode | Behaviour while Redis is down | Use |
|---|---|---|
| `local` (default) | Counters move to a bounded in-memory store in each API process (`RATE_LIMIT_LOCAL_MAX_KEYS`, oldest windows evicted first). Logins keep working, and per-IP limits and per-email lockout still apply, **per instance** rather than cluster-wide | Production with few instances; development |
| `closed` | Every rate-limited endpoint (login, register, forgot/reset, refresh, uploads, …) answers `503 SERVICE_UNAVAILABLE` with `Retry-After: 30` until Redis is back | Production where availability matters less than strict limits |
| `open` | Limits are skipped | Development only: **startup refuses it when `ENV=production`** |

`RATE_LIMIT_ENABLED=false` (development only, also refused in production) turns limiting off entirely. Tests: `tests/unit/test_rate_limit.py` (each mode, window expiry, eviction, production validation) and `tests/integration/test_rate_limit_failure.py` (a real login with Redis unreachable returns 503 in `closed` mode, and in `local` mode still logs users in and returns 429 after the limit).

## Email

Emails are queued to the ARQ worker **after** the transaction commits, so a rolled-back request never sends mail. The worker sends them over SMTP, making up to 4 attempts with 10 s, 60 s and 300 s between them. Links point to `FRONTEND_URL` and use these pages:
- `/verify-email?token=…`
- `/reset-password?token=…`

In development, Mailpit catches every message: http://localhost:8026.

## Audit log

The `audit_logs` table records:
- login success and failure
- logout and logout-all
- refresh reuse
- registration
- email verification
- reset request and completion
- password change
- profile update
- account deletion

Failures and security events are written in their own transaction, so they persist even when the request fails. Successes are written after commit. Rows hold IP, user agent and non-secret metadata only.
