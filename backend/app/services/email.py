"""Transactional email: templates, outbox (queue) and SMTP delivery.

Requests never talk to SMTP directly. `EmailOutbox.send` queues an ARQ job once
the request's transaction has committed; the worker's `send_email` job delivers
it with retries. This keeps response times independent of mail delivery (which
matters for user-enumeration resistance) and never mails a token that was
rolled back.
"""

from __future__ import annotations

import html
from dataclasses import asdict, dataclass
from email.message import EmailMessage as MimeMessage
from email.utils import make_msgid

import aiosmtplib
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.session import run_after_commit
from app.tasks.queue import TaskQueue

logger = get_logger(__name__)

SEND_EMAIL_TASK = "send_email"


@dataclass(frozen=True, slots=True)
class EmailMessage:
    to: str
    subject: str
    text: str
    html: str

    def to_payload(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_payload(cls, payload: dict[str, str]) -> EmailMessage:
        return cls(**payload)


# --------------------------------------------------------------------------
# Templates
# --------------------------------------------------------------------------


def _render(greeting_name: str, paragraphs: list[str], action: tuple[str, str] | None) -> str:
    """Minimal HTML; every dynamic value is escaped."""
    body = [f"<p>Hi {html.escape(greeting_name)},</p>"]
    body += [f"<p>{html.escape(p)}</p>" for p in paragraphs]
    if action:
        label, url = action
        safe_url = html.escape(url, quote=True)
        body.append(
            f'<p><a href="{safe_url}" style="display:inline-block;padding:10px 16px;'
            f'background:#111827;color:#ffffff;border-radius:6px;text-decoration:none">'
            f"{html.escape(label)}</a></p>"
            f'<p style="color:#6b7280;font-size:13px">Or paste this link into your browser:'
            f"<br>{safe_url}</p>"
        )
    body.append('<p style="color:#6b7280;font-size:13px">- AI Placement Analyzer</p>')
    return (
        '<div style="font-family:system-ui,sans-serif;max-width:560px">' + "".join(body) + "</div>"
    )


def _text(greeting_name: str, paragraphs: list[str], action: tuple[str, str] | None) -> str:
    lines = [f"Hi {greeting_name},", "", *[p + "\n" for p in paragraphs]]
    if action:
        lines += [f"{action[0]}: {action[1]}", ""]
    lines.append("- AI Placement Analyzer")
    return "\n".join(lines)


def _message(
    to: str, subject: str, name: str, paragraphs: list[str], action: tuple[str, str] | None = None
) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject=subject,
        text=_text(name, paragraphs, action),
        html=_render(name, paragraphs, action),
    )


class EmailTemplates:
    def __init__(self, settings: Settings) -> None:
        self._frontend = settings.frontend_url
        self._verify_hours = settings.email_verification_ttl_hours
        self._reset_minutes = settings.password_reset_ttl_minutes

    def verify_email(self, to: str, name: str, token: str) -> EmailMessage:
        return _message(
            to,
            "Verify your email address",
            name,
            [
                "Please confirm that this is your email address.",
                f"This link expires in {self._verify_hours} hours and can be used once.",
            ],
            ("Verify email", f"{self._frontend}/verify-email?token={token}"),
        )

    def account_exists(self, to: str, name: str) -> EmailMessage:
        return _message(
            to,
            "Someone tried to sign up with your email",
            name,
            [
                "Someone tried to create a new account using this email address, "
                "but you already have an account.",
                "If this was you, log in instead, or reset your password if you forgot it. "
                "If it wasn't you, you can ignore this email.",
            ],
            ("Reset password", f"{self._frontend}/forgot-password"),
        )

    def reset_password(self, to: str, name: str, token: str) -> EmailMessage:
        return _message(
            to,
            "Reset your password",
            name,
            [
                "We received a request to reset your password.",
                f"This link expires in {self._reset_minutes} minutes and can be used once. "
                "If you didn't ask for this, you can ignore this email; "
                "your password won't change.",
            ],
            ("Reset password", f"{self._frontend}/reset-password?token={token}"),
        )

    def password_changed(self, to: str, name: str) -> EmailMessage:
        return _message(
            to,
            "Your password was changed",
            name,
            [
                "The password for your account was just changed and all other sessions "
                "were signed out.",
                "If you didn't do this, reset your password immediately.",
            ],
            ("Reset password", f"{self._frontend}/forgot-password"),
        )

    def account_deleted(self, to: str, name: str) -> EmailMessage:
        return _message(
            to,
            "Your account was deleted",
            name,
            [
                "Your AI Placement Analyzer account and all of its data have been deleted.",
                "Thank you for using the service.",
            ],
        )


# --------------------------------------------------------------------------
# Outbox and delivery
# --------------------------------------------------------------------------


class EmailOutbox:
    def __init__(self, session: AsyncSession, queue: TaskQueue) -> None:
        self._session = session
        self._queue = queue

    def send(self, message: EmailMessage) -> None:
        """Queue `message` for delivery after the current transaction commits."""

        async def enqueue() -> None:
            await self._queue.enqueue(SEND_EMAIL_TASK, message.to_payload())

        run_after_commit(self._session, enqueue)


class SmtpEmailSender:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def send(self, message: EmailMessage) -> None:
        settings = self._settings
        mime = MimeMessage()
        mime["From"] = settings.mail_from
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime["Message-ID"] = make_msgid(domain="ai-placement-analyzer")
        mime.set_content(message.text)
        mime.add_alternative(message.html, subtype="html")
        await aiosmtplib.send(
            mime,
            hostname=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=(
                settings.smtp_password.get_secret_value() if settings.smtp_password else None
            ),
            use_tls=settings.smtp_use_tls,
            start_tls=settings.smtp_starttls,
            timeout=settings.smtp_timeout_s,
        )
        # Never log the body: it contains single-use tokens.
        logger.info("email_sent", subject=message.subject)
