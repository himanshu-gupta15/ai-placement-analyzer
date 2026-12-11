from __future__ import annotations

import uuid

from fastapi import APIRouter, Response, status

from app.api.cookies import clear_session_cookies, set_session_cookies
from app.api.deps import (
    AuthContextDep,
    AuthServiceDep,
    RequestContextDep,
    SettingsDep,
    UserServiceDep,
)
from app.schemas.auth import (
    ActiveSessionResponse,
    ChangePasswordRequest,
    DeleteAccountRequest,
    SessionResponse,
    UpdateProfileRequest,
    UserResponse,
)

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserResponse, summary="The authenticated user's profile")
async def get_me(auth: AuthContextDep) -> UserResponse:
    return UserResponse.model_validate(auth.user)


@router.patch("/me", response_model=UserResponse, summary="Update profile fields")
async def update_me(
    body: UpdateProfileRequest,
    auth: AuthContextDep,
    service: UserServiceDep,
    ctx: RequestContextDep,
) -> UserResponse:
    user = await service.update_profile(
        user=auth.user,
        full_name=body.full_name,
        theme_preference=body.theme_preference,
        ctx=ctx,
    )
    return UserResponse.model_validate(user)


@router.post(
    "/me/change-password",
    response_model=SessionResponse,
    summary="Change password; other sessions are signed out, this one is renewed",
)
async def change_password(
    body: ChangePasswordRequest,
    response: Response,
    auth: AuthContextDep,
    service: AuthServiceDep,
    ctx: RequestContextDep,
    settings: SettingsDep,
) -> SessionResponse:
    issued = await service.change_password(
        auth=auth,
        current_password=body.current_password,
        new_password=body.new_password,
        ctx=ctx,
    )
    set_session_cookies(response, issued, settings)
    return SessionResponse(
        user=UserResponse.model_validate(issued.user),
        access_token_expires_at=issued.access_token.expires_at,
        session_expires_at=issued.refresh_expires_at,
    )


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Permanently delete the account and all of its data (requires password)",
)
async def delete_me(
    body: DeleteAccountRequest,
    auth: AuthContextDep,
    service: UserServiceDep,
    ctx: RequestContextDep,
    settings: SettingsDep,
) -> Response:
    await service.delete_account(user=auth.user, password=body.password, ctx=ctx)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response, settings)
    return response


@router.get(
    "/me/sessions",
    response_model=list[ActiveSessionResponse],
    summary="Browsers and devices signed in to this account",
)
async def list_sessions(
    auth: AuthContextDep, service: AuthServiceDep
) -> list[ActiveSessionResponse]:
    tokens = await service.list_sessions(auth=auth)
    return [
        ActiveSessionResponse(
            id=t.family_id,
            started_at=t.session_started_at,
            last_active_at=t.created_at,
            expires_at=t.expires_at,
            user_agent=t.user_agent,
            ip_address=str(t.ip_address) if t.ip_address else None,
            current=t.family_id == auth.session_id,
        )
        for t in tokens
    ]


@router.delete(
    "/me/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Sign out another browser or device",
)
async def revoke_session(
    session_id: uuid.UUID,
    auth: AuthContextDep,
    service: AuthServiceDep,
    ctx: RequestContextDep,
) -> Response:
    await service.revoke_session(auth=auth, session_id=session_id, ctx=ctx)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
