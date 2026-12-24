"""An admin manages teachers."""

from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import CamelBody, EmailField, NameField
from ...shared.domain.identity import Role
from ..application.teachers import ApproveTeacher, CreateTeacher, SetTeacherStatus, TeacherQueries

router = APIRouter(route_class=GuardedRoute)
ADMIN: tuple[Role, ...] = ("admin",)


@dataclass(frozen=True)
class TeacherUseCases:
    create: CreateTeacher
    lock: SetTeacherStatus
    unlock: SetTeacherStatus
    approve: ApproveTeacher
    queries: TeacherQueries


def get_use_cases(request: Request) -> TeacherUseCases:
    use_cases: TeacherUseCases = request.app.state.teachers
    return use_cases


UseCases = Annotated[TeacherUseCases, Depends(get_use_cases)]


class TeacherBody(CamelBody):
    email: EmailField
    display_name: NameField


@router.get("/api/admin/teachers")
@access(ADMIN)
def list_teachers(use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.all(identity)


@router.post("/api/admin/teachers", status_code=201)
@access(ADMIN)
def create_teacher(body: TeacherBody, use: UseCases, identity: IdentityDep) -> dict[str, Any]:
    return use.create(identity, body.email, body.display_name)


@router.post("/api/admin/teachers/{id}/lock", status_code=204)
@access(ADMIN)
def lock_teacher(id: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.lock(identity, id)


@router.post("/api/admin/teachers/{id}/unlock", status_code=204)
@access(ADMIN)
def unlock_teacher(id: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.unlock(identity, id)


@router.post("/api/admin/teachers/{id}/approve", status_code=204)
@access(ADMIN)
def approve_teacher(id: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.approve(identity, id)
