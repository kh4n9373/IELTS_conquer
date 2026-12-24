"""Result, review, feedback and statistics endpoints: read the request, call one use case."""

from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import Body, CommentField
from ...shared.domain.identity import Role
from ..application.feedback import DeleteCause, DeleteComment, SaveCause, SaveComment
from ..application.results import ResultQueries
from ..application.stats import AssignmentStats
from ..domain.feedback import Cause

router = APIRouter(route_class=GuardedRoute)
TEACHER: tuple[Role, ...] = ("teacher",)
BOTH: tuple[Role, ...] = ("student", "teacher")
NO_STORE = {"Cache-Control": "no-store"}


@dataclass(frozen=True)
class ReviewUseCases:
    queries: ResultQueries
    save_comment: SaveComment
    delete_comment: DeleteComment
    save_cause: SaveCause
    delete_cause: DeleteCause
    stats: AssignmentStats


def get_use_cases(request: Request) -> ReviewUseCases:
    use_cases: ReviewUseCases = request.app.state.review
    return use_cases


UseCases = Annotated[ReviewUseCases, Depends(get_use_cases)]
QuestionNumber = Annotated[int, Path(ge=1, le=1000)]


class CommentBody(Body):
    text: CommentField


class CauseBody(Body):
    cause: Cause


@router.get("/api/assignments/{id}/stats")
@access(TEACHER)
def assignment_stats(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.stats(identity, id)


@router.get("/api/attempts/{id}/result")
@access(BOTH)
def result(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return JSONResponse(use.queries.result(identity, id), headers=NO_STORE)


@router.get("/api/attempts/{id}/review")
@access(BOTH)
def review(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return JSONResponse(use.queries.review(identity, id), headers=NO_STORE)


@router.put("/api/attempts/{id}/comments/{number}")
@access(TEACHER)
def save_comment(
    id: UUID, number: QuestionNumber, body: CommentBody, use: UseCases, identity: IdentityDep
) -> Any:
    return use.save_comment(identity, id, number, body.text)


@router.delete("/api/attempts/{id}/comments/{number}", status_code=204)
@access(TEACHER)
def delete_comment(id: UUID, number: QuestionNumber, use: UseCases, identity: IdentityDep) -> None:
    use.delete_comment(identity, id, number)


@router.put("/api/attempts/{id}/causes/{number}")
@access(TEACHER)
def save_cause(
    id: UUID, number: QuestionNumber, body: CauseBody, use: UseCases, identity: IdentityDep
) -> Any:
    return use.save_cause(identity, id, number, body.cause)


@router.delete("/api/attempts/{id}/causes/{number}", status_code=204)
@access(TEACHER)
def delete_cause(id: UUID, number: QuestionNumber, use: UseCases, identity: IdentityDep) -> None:
    use.delete_cause(identity, id, number)
