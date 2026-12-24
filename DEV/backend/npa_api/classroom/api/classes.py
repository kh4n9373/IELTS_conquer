from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import Body, NameField
from ...shared.domain.identity import Role
from ..application.classes import ArchiveClass, ClassQueries, CreateClass, RemoveStudent, RenameClass

router = APIRouter(route_class=GuardedRoute)
TEACHER: tuple[Role, ...] = ("teacher",)
MEMBERS: tuple[Role, ...] = ("teacher", "student")


@dataclass(frozen=True)
class ClassUseCases:
    create: CreateClass
    rename: RenameClass
    archive: ArchiveClass
    remove_student: RemoveStudent
    queries: ClassQueries


def get_use_cases(request: Request) -> ClassUseCases:
    use_cases: ClassUseCases = request.app.state.classes
    return use_cases


UseCases = Annotated[ClassUseCases, Depends(get_use_cases)]


class ClassBody(Body):
    name: NameField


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
@access(TEACHER)
def archive_class(id: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.archive(identity, id)


# `studentId` as in the path: the path is also the name of the request counter.
@router.delete("/api/classes/{id}/members/{studentId}", status_code=204)
@access(TEACHER)
def remove_member(id: UUID, studentId: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.remove_student(identity, id, studentId)
