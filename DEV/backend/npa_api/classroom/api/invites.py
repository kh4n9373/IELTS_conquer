from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from ...identity.api.consent import RegisterConsents
from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import CamelBody, EmailField, InviteCode, NameField, PasswordField
from ...shared.domain.identity import Role
from ..application.invites import (
    CreateInvite,
    DisableInvite,
    JoinClass,
    ListInvites,
    PreviewInvite,
    RegisterStudent,
)

router = APIRouter(route_class=GuardedRoute)
LIMIT = 20
TEACHER: tuple[Role, ...] = ("teacher",)
MEMBERS: tuple[Role, ...] = ("teacher", "student")


@dataclass(frozen=True)
class InviteUseCases:
    list: ListInvites
    create: CreateInvite
    disable: DisableInvite
    preview: PreviewInvite
    register: RegisterStudent
    join: JoinClass


def get_use_cases(request: Request) -> InviteUseCases:
    use_cases: InviteUseCases = request.app.state.invites
    return use_cases


UseCases = Annotated[InviteUseCases, Depends(get_use_cases)]


class InviteBody(CamelBody):
    expires_in_days: Annotated[int, Field(ge=1, le=90)]


class RegisterBody(CamelBody):
    email: EmailField
    password: PasswordField
    display_name: NameField
    age_group: Literal["18_plus", "under_18"]
    consents: RegisterConsents


@router.get("/api/classes/{id}/invites")
@access(MEMBERS)
def list_invites(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.list(identity, id)


@router.post("/api/classes/{id}/invites", status_code=201)
@access(MEMBERS)
def create_invite(id: UUID, body: InviteBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.create(identity, id, body.expires_in_days)


@router.post("/api/invites/{id}/disable", status_code=204)
@access(TEACHER)
def disable_invite(id: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.disable(identity, id)


@router.get("/api/invites/{code}")
@access("public", limit=LIMIT)
def preview_invite(code: InviteCode, use: UseCases) -> dict[str, str]:
    return {"className": use.preview(code)}


@router.post("/api/invites/{code}/register", status_code=201)
@access("public", limit=LIMIT)
def register(code: InviteCode, body: RegisterBody, use: UseCases) -> dict[str, Any]:
    user_id = use.register(
        code,
        email=body.email,
        password=body.password,
        display_name=body.display_name,
        age_group=body.age_group,
        core_learning=body.consents.core_learning,
        ai_processing=body.consents.ai_processing,
    )
    return {"id": user_id}


@router.post("/api/invites/{code}/join", status_code=204)
@access(("student",), limit=LIMIT)
def join(code: InviteCode, use: UseCases, identity: IdentityDep) -> None:
    use.join(identity, code)
