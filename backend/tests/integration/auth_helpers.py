"""Helpers for authentication integration tests: real HTTP flows, a real ARQ
worker (burst mode) delivering through real SMTP into Mailpit."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from arq.worker import Worker

from app.core.config import Settings
from app.core.redis import create_arq_redis
from app.services.email import SmtpEmailSender
from app.tasks.email import send_email
from tests.conftest import mailpit_settings

STRONG_PASSWORD = "violet-harbor-lantern-42"
OTHER_STRONG_PASSWORD = "copper-meadow-whistle-97"

COOKIE_ACCESS = "__Secure-access_token"
COOKIE_REFRESH = "__Secure-refresh_token"
COOKIE_CSRF = "__Secure-csrf_token"

_TOKEN_IN_LINK = re.compile(r"token=([A-Za-z0-9_\-]+)")


def new_email(prefix: str = "user") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}@example.com"


async def deliver_queued_emails(settings: Settings) -> None:
    """Run a real ARQ worker until the queue is empty (emails go to Mailpit)."""
    redis = create_arq_redis(settings)
    worker = Worker(
        functions=[send_email],
        redis_pool=redis,
        queue_name=settings.queue_name,
        burst=True,
        handle_signals=False,
        poll_delay=0.05,
        ctx={"email_sender": SmtpEmailSender(settings)},
    )
    try:
        await worker.main()
    finally:
        # Not worker.close(): it calls a deprecated redis API; the pool is ours.
        await redis.aclose()


async def mailbox(to: str) -> list[dict[str, Any]]:
    """Messages Mailpit received for `to`, newest first, with full text bodies."""
    api, _ = mailpit_settings()
    async with httpx.AsyncClient(base_url=api, timeout=10) as http:
        found = await http.get("/api/v1/search", params={"query": f'to:"{to}"'})
        found.raise_for_status()
        messages = []
        for summary in found.json().get("messages", []):
            detail = await http.get(f"/api/v1/message/{summary['ID']}")
            detail.raise_for_status()
            messages.append(detail.json())
        return messages


async def emails_for(settings: Settings, to: str) -> list[dict[str, Any]]:
    await deliver_queued_emails(settings)
    return await mailbox(to)


def token_from(message: dict[str, Any]) -> str:
    match = _TOKEN_IN_LINK.search(message["Text"])
    assert match, "no token link in email"
    return match.group(1)


@dataclass
class Session:
    """Cookies of one logged-in browser."""

    cookies: httpx.Cookies

    @property
    def csrf(self) -> str:
        value = self.cookies.get(COOKIE_CSRF)
        assert value
        return value

    @property
    def refresh_token(self) -> str:
        value = self.cookies.get(COOKIE_REFRESH)
        assert value
        return value

    @property
    def access_token(self) -> str:
        value = self.cookies.get(COOKIE_ACCESS)
        assert value
        return value

    def headers(self) -> dict[str, str]:
        return {"X-CSRF-Token": self.csrf}


async def register(
    client: httpx.AsyncClient,
    email: str,
    password: str = STRONG_PASSWORD,
    full_name: str = "Asha Verma",
) -> httpx.Response:
    return await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": full_name},
    )


async def login(
    client: httpx.AsyncClient, email: str, password: str = STRONG_PASSWORD
) -> httpx.Response:
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


async def register_and_login(
    client: httpx.AsyncClient, email: str | None = None, password: str = STRONG_PASSWORD
) -> tuple[str, Session]:
    """Register + log in with a fresh cookie jar; returns (email, session)."""
    email = email or new_email()
    assert (await register(client, email, password)).status_code == 202
    client.cookies.clear()
    response = await login(client, email, password)
    assert response.status_code == 200, response.text
    session = Session(cookies=httpx.Cookies(client.cookies))
    return email, session


def use(client: httpx.AsyncClient, session: Session) -> None:
    """Make `client` act as the browser holding `session`'s cookies."""
    client.cookies.clear()
    client.cookies.update(session.cookies)


def set_cookie_headers(response: httpx.Response) -> dict[str, str]:
    """Raw Set-Cookie headers keyed by cookie name."""
    result = {}
    for header in response.headers.get_list("set-cookie"):
        name = header.split("=", 1)[0]
        result[name] = header
    return result
