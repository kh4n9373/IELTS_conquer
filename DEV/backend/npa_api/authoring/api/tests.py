"""Test endpoints: read the request, call one use case, return its answer."""

from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import model_validator

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import CamelBody, NameField
from ...shared.domain.identity import Role
from ..application.ports import NewTest
from ..application.structure import Minutes, StructureBody
from ..application.test_queries import TestQueries
from ..application.tests import ArchiveTest, CreateTest, NotReady, PublishTest, SaveStructure, UpdateTest
from ..domain.test import Authoring, SourceType, TestType

router = APIRouter(route_class=GuardedRoute)
TEACHER: tuple[Role, ...] = ("teacher",)


@dataclass(frozen=True)
class TestUseCases:
    create: CreateTest
    update: UpdateTest
    save_structure: SaveStructure
    publish: PublishTest
    archive: ArchiveTest
    queries: TestQueries


def get_use_cases(request: Request) -> TestUseCases:
    use_cases: TestUseCases = request.app.state.tests
    return use_cases


UseCases = Annotated[TestUseCases, Depends(get_use_cases)]


class CreateBody(CamelBody):
    title: NameField
    source_type: SourceType
    test_type: TestType
    duration_minutes: Minutes
    authoring: Authoring = "pdf"


class PatchBody(CamelBody):
    title: NameField | None = None
    source_type: SourceType | None = None
    test_type: TestType | None = None
    duration_minutes: Minutes | None = None

    @model_validator(mode="after")
    def check(self) -> "PatchBody":
        given = self.model_fields_set
        if not given or any(getattr(self, name) is None for name in given):
            raise ValueError("invalid patch")
        return self


@router.get("/api/tests")
@access(TEACHER)
def list_tests(use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.all(identity)


@router.post("/api/tests", status_code=201)
@access(TEACHER)
def create_test(body: CreateBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.create(identity, NewTest(**body.model_dump()))


@router.get("/api/tests/{id}")
@access(TEACHER)
def get_test(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.one(identity, id)


@router.patch("/api/tests/{id}")
@access(TEACHER)
def update_test(id: UUID, body: PatchBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.update(identity, id, body.model_dump(exclude_unset=True, by_alias=True))


@router.put("/api/tests/{id}/structure")
@access(TEACHER)
def put_structure(id: UUID, body: StructureBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.save_structure(identity, id, body)


@router.get("/api/tests/{id}/readiness")
@access(TEACHER)
def get_readiness(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.readiness(identity, id)


@router.post("/api/tests/{id}/publish")
@access(TEACHER)
def publish_test(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    result = use.publish(identity, id)
    if isinstance(result, NotReady):
        return JSONResponse({"error": "not_ready", "blockers": result.blockers}, status_code=409)
    return result


@router.post("/api/tests/{id}/archive")
@access(TEACHER)
def archive_test(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.archive(identity, id)
