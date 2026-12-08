"""Email delivery job (queued by app.services.email.EmailOutbox)."""

from __future__ import annotations

from typing import Any

from aiosmtplib import SMTPException
from arq import Retry

from app.core.logging import get_logger
from app.services.email import EmailMessage, SmtpEmailSender

logger = get_logger(__name__)

RETRY_DELAYS_S = (10, 60, 300)


async def send_email(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    sender: SmtpEmailSender = ctx["email_sender"]
    try:
        await sender.send(EmailMessage.from_payload(payload))
    except (SMTPException, OSError, TimeoutError) as exc:
        attempt = int(ctx.get("job_try", 1))
        logger.warning("email_send_failed", attempt=attempt, error_type=type(exc).__name__)
        if attempt <= len(RETRY_DELAYS_S):
            raise Retry(defer=RETRY_DELAYS_S[attempt - 1]) from exc
        raise
