"""Assignment endpoints: read the request, call one use case, return its answer."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import AfterValidator, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

from ...core.http import Body, GuardedRoute, IdentityDep, access
from ...shared.domain.identity import Role
from ..application.assignment_queries import AssignmentQueries
from ..application.assignments import CancelAssignment, CreateAssignment, NewAssignment, UpdateAssignment
from ..domain.assignment import Mode, ReleasePolicy

router = APIRouter(route_class=GuardedRoute)
TEACHER: tuple[Role, ...] = ("teacher",)
STUDENT: tuple[Role, ...] = ("student",)


@dataclass(frozen=True)
class AssignmentUseCases:
    create: CreateAssignment
    update: UpdateAssignment
    cancel: CancelAssignment
    queries: AssignmentQueries


def get_use_cases(request: Request) -> AssignmentUseCases:
    use_cases: AssignmentUseCases = request.app.state.assignments
    return use_cases


UseCases = Annotated[AssignmentUseCases, Depends(get_use_cases)]


def aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("time zone required")
    return value


Id = Annotated[UUID, Field(strict=False)]
Instant = Annotated[datetime, Field(strict=False), AfterValidator(aware)]
AttemptLimit = Annotated[int, Field(ge=1, le=5)]


class CamelBody(Body):
    """`test_id` here is `testId` in the JSON."""

    model_config = ConfigDict(alias_generator=to_camel)


class CreateBody(CamelBody):
    test_id: Id
    class_id: Id
    student_ids: Annotated[list[Id], Field(max_length=500)] | None = None
    opens_at: Instant
    due_at: Instant
    max_attempts: AttemptLimit
    mode: Mode
    release_policy: ReleasePolicy | None = None
    release_at: Instant | None = None


class PatchBody(CamelBody):
    opens_at: Instant | None = None
    due_at: Instant | None = None
    max_attempts: AttemptLimit | None = None
    mode: Mode | None = None
    release_policy: ReleasePolicy | None = None
    release_at: Instant | None = None

    @model_validator(mode="after")
    def check(self) -> "PatchBody":
        given = self.model_fields_set
        if not given or any(getattr(self, name) is None for name in given - {"release_at"}):
            raise ValueError("invalid patch")
        return self


@router.get("/api/assignments")
@access(TEACHER)
def list_assignments(use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.all(identity)


@router.post("/api/assignments", status_code=201)
@access(TEACHER)
def create_assignment(body: CreateBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.create(identity, NewAssignment(**body.model_dump()))


@router.get("/api/assignments/{id}")
@access(TEACHER)
def get_assignment(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.one(identity, id)


@router.patch("/api/assignments/{id}")
@access(TEACHER)
def update_assignment(id: UUID, body: PatchBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.update(identity, id, body.model_dump(exclude_unset=True))


@router.post("/api/assignments/{id}/cancel", status_code=204)
@access(TEACHER)
def cancel_assignment(id: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.cancel(identity, id)


@router.get("/api/my/assignments")
@access(STUDENT)
def my_assignments(use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.mine(identity)
