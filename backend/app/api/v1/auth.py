from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.cookies import CookieNames, clear_session_cookies, set_session_cookies
from app.api.deps import (
    AuthContextDep,
    AuthServiceDep,
    RequestContextDep,
    SettingsDep,
    rate_limit_by_ip,
)
from app.core.rate_limit import (
    FORGOT_PASSWORD_PER_IP,
    LOGIN_PER_IP,
    REFRESH_PER_IP,
    REGISTER_PER_IP,
    TOKEN_SUBMIT_PER_IP,
)
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    MessageResponse,
    RegisterRequest,
    ResetPasswordRequest,
    SessionResponse,
    UserResponse,
    VerifyEmailRequest,
)
from app.services.auth import IssuedSession

router = APIRouter(prefix="/auth", tags=["auth"])

REGISTER_MESSAGE = (
    "Thanks! If this email can be used for a new account, we've sent a verification link. "
    "Check your inbox to continue."
)
FORGOT_MESSAGE = "If an account exists for this email, we've sent a password reset link."


def _session_response(issued: IssuedSession) -> SessionResponse:
    return SessionResponse(
        user=UserResponse.model_validate(issued.user),
        access_token_expires_at=issued.access_token.expires_at,
        session_expires_at=issued.refresh_expires_at,
    )


@router.post(
    "/register",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
    dependencies=[Depends(rate_limit_by_ip(REGISTER_PER_IP))],
    summary="Create an account (response does not reveal whether the email exists)",
)
async def register(
    body: RegisterRequest, service: AuthServiceDep, ctx: RequestContextDep
) -> MessageResponse:
    await service.register(
        email=body.email, password=body.password, full_name=body.full_name, ctx=ctx
    )
    return MessageResponse(message=REGISTER_MESSAGE)


@router.post(
    "/login",
    response_model=SessionResponse,
    dependencies=[Depends(rate_limit_by_ip(LOGIN_PER_IP))],
    summary="Log in; sets HttpOnly session cookies",
)
async def login(
    body: LoginRequest,
    response: Response,
    service: AuthServiceDep,
    ctx: RequestContextDep,
    settings: SettingsDep,
) -> SessionResponse:
    issued = await service.login(email=body.email, password=body.password, ctx=ctx)
    set_session_cookies(response, issued, settings)
    return _session_response(issued)


@router.post(
    "/refresh",
    response_model=SessionResponse,
    dependencies=[Depends(rate_limit_by_ip(REFRESH_PER_IP))],
    summary="Rotate the refresh token and issue a new access token",
)
async def refresh(
    request: Request,
    response: Response,
    service: AuthServiceDep,
    ctx: RequestContextDep,
    settings: SettingsDep,
) -> SessionResponse:
    token = request.cookies.get(CookieNames(settings).refresh)
    issued = await service.refresh(refresh_token=token, ctx=ctx)
    set_session_cookies(response, issued, settings)
    return _session_response(issued)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="End the current session (idempotent)",
)
async def logout(
    request: Request, service: AuthServiceDep, ctx: RequestContextDep, settings: SettingsDep
) -> Response:
    await service.logout(refresh_token=request.cookies.get(CookieNames(settings).refresh), ctx=ctx)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response, settings)
    return response


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="End every session of the current user",
)
async def logout_all(
    auth: AuthContextDep, service: AuthServiceDep, ctx: RequestContextDep, settings: SettingsDep
) -> Response:
    await service.logout_all(user=auth.user, ctx=ctx)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response, settings)
    return response


@router.post(
    "/verify-email",
    response_model=MessageResponse,
    dependencies=[Depends(rate_limit_by_ip(TOKEN_SUBMIT_PER_IP))],
)
async def verify_email(
    body: VerifyEmailRequest, service: AuthServiceDep, ctx: RequestContextDep
) -> MessageResponse:
    await service.verify_email(token=body.token, ctx=ctx)
    return MessageResponse(message="Your email address is verified.")


@router.post(
    "/resend-verification",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
)
async def resend_verification(auth: AuthContextDep, service: AuthServiceDep) -> MessageResponse:
    await service.resend_verification(user=auth.user)
    return MessageResponse(message="If your email is not verified yet, we've sent a new link.")


@router.post(
    "/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
    dependencies=[Depends(rate_limit_by_ip(FORGOT_PASSWORD_PER_IP))],
    summary="Request a reset link (response does not reveal whether the email exists)",
)
async def forgot_password(
    body: ForgotPasswordRequest, service: AuthServiceDep, ctx: RequestContextDep
) -> MessageResponse:
    await service.request_password_reset(email=body.email, ctx=ctx)
    return MessageResponse(message=FORGOT_MESSAGE)


@router.post(
    "/reset-password",
    response_model=MessageResponse,
    dependencies=[Depends(rate_limit_by_ip(TOKEN_SUBMIT_PER_IP))],
    summary="Set a new password with a single-use reset token; ends all sessions",
)
async def reset_password(
    body: ResetPasswordRequest, service: AuthServiceDep, ctx: RequestContextDep
) -> MessageResponse:
    await service.reset_password(token=body.token, new_password=body.new_password, ctx=ctx)
    return MessageResponse(message="Your password has been reset. Please log in.")
