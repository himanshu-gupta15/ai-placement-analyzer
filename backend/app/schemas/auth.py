from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.models.enums import ThemePreference


def _normalize_email(value: str) -> str:
    return value.strip().lower()


def _clean_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).strip()
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ValueError("must not contain control characters")
    if not value:
        raise ValueError("must not be empty")
    return " ".join(value.split())


Email = Annotated[EmailStr, Field(max_length=254), AfterValidator(_normalize_email)]
FullName = Annotated[str, Field(min_length=1, max_length=120), AfterValidator(_clean_name)]
# Strength is checked by the service (it needs the email/name); the bound here
# only stops absurd payloads before hashing.
NewPassword = Annotated[str, Field(min_length=1, max_length=256)]
AnyPassword = Annotated[str, Field(min_length=1, max_length=1024)]
OpaqueToken = Annotated[
    str, StringConstraints(min_length=20, max_length=200, pattern=r"^[A-Za-z0-9_\-]+$")
]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class RegisterRequest(_Request):
    email: Email
    password: NewPassword
    full_name: FullName


class LoginRequest(_Request):
    email: Email
    password: AnyPassword


class ForgotPasswordRequest(_Request):
    email: Email


class ResetPasswordRequest(_Request):
    token: OpaqueToken
    new_password: NewPassword


class VerifyEmailRequest(_Request):
    token: OpaqueToken


class ChangePasswordRequest(_Request):
    current_password: AnyPassword
    new_password: NewPassword


class DeleteAccountRequest(_Request):
    password: AnyPassword


class UpdateProfileRequest(_Request):
    full_name: FullName | None = None
    theme_preference: ThemePreference | None = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    is_verified: bool
    theme_preference: ThemePreference
    created_at: datetime


class SessionResponse(BaseModel):
    """Tokens are delivered only as HttpOnly cookies, never in the body."""

    user: UserResponse
    access_token_expires_at: datetime
    session_expires_at: datetime


class MessageResponse(BaseModel):
    message: str


class ActiveSessionResponse(BaseModel):
    """A signed-in browser or device (one refresh-token family)."""

    id: uuid.UUID
    started_at: datetime
    last_active_at: datetime = Field(description="When the session last refreshed its tokens")
    expires_at: datetime
    user_agent: str | None
    ip_address: str | None
    current: bool
