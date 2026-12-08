"""Authentication cookies.

| cookie          | HttpOnly | SameSite | Path         | purpose                         |
|-----------------|----------|----------|--------------|---------------------------------|
| access_token    | yes      | Lax      | /api         | short-lived JWT                 |
| refresh_token   | yes      | Strict   | /api/v1/auth | rotation; only sent to auth API |
| csrf_token      | no       | Lax      | /            | echoed in X-CSRF-Token header   |

With COOKIE_SECURE=true every cookie is `Secure` and named with the
`__Secure-` prefix, which browsers refuse to set over plain HTTP.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.core.config import Settings
from app.core.errors import SessionTerminatedError, error_response
from app.services.auth import IssuedSession

CSRF_HEADER = "X-CSRF-Token"


class CookieNames:
    def __init__(self, settings: Settings) -> None:
        prefix = "__Secure-" if settings.cookie_secure else ""
        self.access = f"{prefix}access_token"
        self.refresh = f"{prefix}refresh_token"
        self.csrf = f"{prefix}csrf_token"


def _paths(settings: Settings) -> tuple[str, str]:
    api_root = "/" + settings.api_v1_prefix.strip("/").split("/")[0]
    return api_root, f"{settings.api_v1_prefix}/auth"


def set_session_cookies(response: Response, issued: IssuedSession, settings: Settings) -> None:
    names = CookieNames(settings)
    access_path, refresh_path = _paths(settings)
    now = datetime.now(UTC)
    access_max_age = max(int((issued.access_token.expires_at - now).total_seconds()), 0)
    session_max_age = max(int((issued.refresh_expires_at - now).total_seconds()), 0)
    secure, domain = settings.cookie_secure, settings.cookie_domain or None

    response.set_cookie(
        names.access,
        issued.access_token.token,
        max_age=access_max_age,
        path=access_path,
        httponly=True,
        samesite="lax",
        secure=secure,
        domain=domain,
    )
    response.set_cookie(
        names.refresh,
        issued.refresh_token,
        max_age=session_max_age,
        path=refresh_path,
        httponly=True,
        samesite="strict",
        secure=secure,
        domain=domain,
    )
    response.set_cookie(
        names.csrf,
        issued.csrf_token,
        max_age=session_max_age,
        path="/",
        httponly=False,
        samesite="lax",
        secure=secure,
        domain=domain,
    )


def clear_session_cookies(response: Response, settings: Settings) -> None:
    names = CookieNames(settings)
    access_path, refresh_path = _paths(settings)
    secure, domain = settings.cookie_secure, settings.cookie_domain or None
    response.delete_cookie(
        names.access, path=access_path, httponly=True, samesite="lax", secure=secure, domain=domain
    )
    response.delete_cookie(
        names.refresh,
        path=refresh_path,
        httponly=True,
        samesite="strict",
        secure=secure,
        domain=domain,
    )
    response.delete_cookie(
        names.csrf, path="/", httponly=False, samesite="lax", secure=secure, domain=domain
    )


async def _session_terminated_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, SessionTerminatedError)
    response = error_response(
        request, status_code=exc.status_code, code=exc.code, message=exc.message
    )
    clear_session_cookies(response, request.app.state.settings)
    return response


def register_cookie_handlers(app: FastAPI) -> None:
    """A terminated session also clears the client's (now useless) auth cookies."""
    app.add_exception_handler(SessionTerminatedError, _session_terminated_handler)
