"""Pure-ASGI middleware: request IDs, access logging, metrics and security headers."""

from __future__ import annotations

import json
import re
import time
import uuid

import structlog
from fastapi import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import metrics
from app.core.logging import get_logger

logger = get_logger("app.access")

_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._\-]{8,64}$")

SECURITY_HEADERS: dict[bytes, bytes] = {
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"strict-origin-when-cross-origin",
    b"permissions-policy": b"camera=(), microphone=(), geolocation=()",
    b"cross-origin-opener-policy": b"same-origin",
}
# The API serves JSON and files, never pages: nothing may load or frame it. The
# interactive docs (development only) need their CDN assets, so they are exempt.
API_CSP = b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
DOCS_PATHS = ("/api/docs", "/api/openapi.json")
HSTS = b"max-age=31536000; includeSubDomains"


def route_template(scope: Scope) -> str:
    """The matched route's path template, so metric labels stay bounded."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else metrics.UNMATCHED_ROUTE


class RequestContextMiddleware:
    """Assigns a request id, binds it to the log context and logs each request.

    An incoming `X-Request-ID` is reused only if it looks like a safe identifier,
    so clients cannot inject arbitrary text into logs.
    """

    def __init__(self, app: ASGIApp, *, hsts: bool = False) -> None:
        self.app = app
        self.extra_headers: dict[bytes, bytes] = {}
        if hsts:  # production only: HTTPS is guaranteed there
            self.extra_headers[b"strict-transport-security"] = HSTS

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        headers_to_add = dict(SECURITY_HEADERS)
        headers_to_add.update(self.extra_headers)
        if not path.startswith(DOCS_PATHS):
            headers_to_add[b"content-security-policy"] = API_CSP

        incoming = _header(scope, b"x-request-id")
        request_id = (
            incoming if incoming and _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        )
        scope.setdefault("state", {})["request_id"] = request_id

        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = list(message.get("headers", []))
                existing = {name.lower() for name, _ in headers}
                if b"x-request-id" not in existing:
                    headers.append((b"x-request-id", request_id.encode()))
                for name, value in headers_to_add.items():
                    if name not in existing:
                        headers.append((name, value))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            duration_ms = round(elapsed * 1000, 2)
            method = str(scope.get("method", ""))
            route = route_template(scope)
            if route != "/metrics":  # don't let scrapes dominate the request metrics
                metrics.HTTP_REQUESTS.labels(method, route, str(status_code)).inc()
                metrics.HTTP_DURATION.labels(method, route).observe(elapsed)
            logger.info(
                "request",
                method=scope.get("method"),
                path=scope.get("path"),
                status=status_code,
                duration_ms=duration_ms,
            )
            structlog.contextvars.unbind_contextvars("request_id")


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            try:
                return str(value.decode("latin-1"))
            except UnicodeDecodeError:
                return None
    return None


TOO_LARGE_MESSAGE = "The request is larger than the upload limit."


class BodySizeLimitMiddleware:
    """Refuse request bodies above `max_bytes` before they are read or spooled.

    A declared Content-Length above the limit is answered with 413 at once.
    Bodies without one (chunked) are counted while streaming, and reading
    stops with 413 as soon as the limit is crossed, so an oversized upload
    can never fill memory or the multipart parser's temporary files.
    """

    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = _header(scope, b"content-length")
        if declared is not None:
            try:
                too_large = int(declared) > self.max_bytes
            except ValueError:
                too_large = False
            if too_large:
                await _send_too_large(send)
                return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # FastAPI's HTTPException: the body reader re-raises it as is
                    # (anything else would be reported as a 400 parse error).
                    raise HTTPException(status_code=413, detail=TOO_LARGE_MESSAGE)
            return message

        await self.app(scope, limited_receive, send)


async def _send_too_large(send: Send) -> None:
    body = json.dumps(
        {
            "error": {
                "code": "PAYLOAD_TOO_LARGE",
                "message": TOO_LARGE_MESSAGE,
                "details": {},
                "request_id": None,
            }
        }
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
