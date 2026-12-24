"""Sign-in endpoints and the session cookie."""

from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from ...shared.api.http import SESSION_COOKIE, GuardedRoute, access
from ...shared.application.fields import (
    Body,
    CredentialField,
    EmailField,
    LoginPassword,
    PasswordField,
    TokenField,
)
from ..application.sign_in import (
    RESET_TTL,
    SESSION_TTL,
    ResetPassword,
    SendPasswordLink,
    Session,
    SignIn,
    SignInWithGoogle,
    SignOut,
)

router = APIRouter(route_class=GuardedRoute)
AUTH_LIMIT = 10


@dataclass(frozen=True)
class AuthUseCases:
    sign_in: SignIn
    sign_in_with_google: SignInWithGoogle
    sign_out: SignOut
    send_password_link: SendPasswordLink
    reset_password: ResetPassword
    secure_cookies: bool


def get_use_cases(request: Request) -> AuthUseCases:
    use_cases: AuthUseCases = request.app.state.auth
    return use_cases


UseCases = Annotated[AuthUseCases, Depends(get_use_cases)]


def set_session_cookie(response: Response, session: Session, *, secure: bool) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        session.token,
        path="/",
        httponly=True,
        samesite="lax",
        secure=secure,
        max_age=int(SESSION_TTL.total_seconds()),
    )


class LoginBody(Body):
    email: EmailField
    password: LoginPassword


class GoogleBody(Body):
    credential: CredentialField


class ForgotBody(Body):
    email: EmailField


class ResetBody(Body):
    token: TokenField
    password: PasswordField


@router.post("/api/auth/login")
@access("public", limit=AUTH_LIMIT)
def login(body: LoginBody, use: UseCases, response: Response) -> dict[str, Any]:
    session = use.sign_in(body.email, body.password)
    set_session_cookie(response, session, secure=use.secure_cookies)
    return {"id": session.user_id}


@router.get("/api/auth/config")
@access("public")
def auth_config(use: UseCases) -> dict[str, Any]:
    google = use.sign_in_with_google.google
    return {"googleClientId": google.client_id if google else None}


@router.post("/api/auth/google")
@access("public", limit=AUTH_LIMIT)
def google_login(body: GoogleBody, use: UseCases, response: Response) -> dict[str, Any]:
    result = use.sign_in_with_google(body.credential)
    if isinstance(result, Session):
        set_session_cookie(response, result, secure=use.secure_cookies)
        return {"id": result.user_id, "next": "home"}
    return {
        "next": "onboarding",
        "ticket": result.token,
        "email": result.email,
        "name": result.name,
        "avatarUrl": result.picture,
    }


@router.post("/api/auth/logout", status_code=204)
@access("public")
def logout(request: Request, use: UseCases, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        use.sign_out(token)
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.post("/api/auth/forgot", status_code=204)
@access("public", limit=AUTH_LIMIT)
def forgot(body: ForgotBody, use: UseCases) -> None:
    use.send_password_link(body.email, RESET_TTL, "Đặt lại mật khẩu")


@router.post("/api/auth/reset", status_code=204)
@access("public", limit=AUTH_LIMIT)
def reset(body: ResetBody, use: UseCases) -> None:
    use.reset_password(body.token, body.password)
