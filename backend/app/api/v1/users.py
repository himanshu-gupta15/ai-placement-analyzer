from __future__ import annotations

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
