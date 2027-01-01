from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import Body, EmailField, NameField
from ...shared.domain.identity import Role
from ..application.classes import (
    AddTeacher,
    ArchiveClass,
    ClassQueries,
    CreateClass,
    RemoveStudent,
    RemoveTeacher,
    RenameClass,
    UpdateMemberPermissions,
)
from ..domain.permissions import StudentPermissionCode

router = APIRouter(route_class=GuardedRoute)
TEACHER: tuple[Role, ...] = ("teacher",)
TEACHER_OR_ADMIN: tuple[Role, ...] = ("teacher", "admin")
MEMBERS: tuple[Role, ...] = ("teacher", "student")
CLASS_VIEWERS: tuple[Role, ...] = ("teacher", "student", "admin")


@dataclass(frozen=True)
class ClassUseCases:
    create: CreateClass
    rename: RenameClass
    archive: ArchiveClass
    remove_student: RemoveStudent
    update_member_permissions: UpdateMemberPermissions
    add_teacher: AddTeacher
    remove_teacher: RemoveTeacher
    queries: ClassQueries


def get_use_cases(request: Request) -> ClassUseCases:
    use_cases: ClassUseCases = request.app.state.classes
    return use_cases


UseCases = Annotated[ClassUseCases, Depends(get_use_cases)]


class ClassBody(Body):
    name: NameField


class AddTeacherBody(Body):
    email: EmailField


class UpdateMemberPermissionsBody(Body):
    permissions: list[StudentPermissionCode]


@router.get("/api/classes")
@access(MEMBERS)
def list_classes(use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.all(identity)


@router.post("/api/classes", status_code=201)
@access(TEACHER)
def create_class(body: ClassBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.create(identity, body.name)


@router.get("/api/classes/{id}")
@access(MEMBERS)
def get_class(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.one(identity, id)


@router.patch("/api/classes/{id}")
@access(TEACHER)
def update_class(id: UUID, body: ClassBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.rename(identity, id, body.name)


@router.post("/api/classes/{id}/archive", status_code=204)
@access(TEACHER_OR_ADMIN)
def archive_class(id: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.archive(identity, id)


# `studentId` as in the path: the path is also the name of the request counter.
@router.delete("/api/classes/{id}/members/{studentId}", status_code=204)
@access(TEACHER)
def remove_member(id: UUID, studentId: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.remove_student(identity, id, studentId)


@router.patch("/api/classes/{id}/members/{studentId}/permissions")
@access(TEACHER_OR_ADMIN)
def update_member_permissions(
    id: UUID,
    studentId: UUID,
    body: UpdateMemberPermissionsBody,
    use: UseCases,
    identity: IdentityDep,
) -> Any:
    return use.update_member_permissions(identity, id, studentId, list(body.permissions))


@router.get("/api/classes/{id}/teachers")
@access(CLASS_VIEWERS)
def list_class_teachers(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.teachers(identity, id)


@router.post("/api/classes/{id}/teachers", status_code=201)
@access(TEACHER_OR_ADMIN)
def add_class_teacher(id: UUID, body: AddTeacherBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.add_teacher(identity, id, body.email)


@router.delete("/api/classes/{id}/teachers/{teacherId}", status_code=204)
@access(TEACHER_OR_ADMIN)
def remove_class_teacher(id: UUID, teacherId: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.remove_teacher(identity, id, teacherId)
