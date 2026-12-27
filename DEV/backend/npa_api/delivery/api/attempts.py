"""Exam room endpoints: read the request, call one use case, return its answer."""

from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, Field

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import CamelBody
from ...shared.domain.answers import MAX_ANSWER
from ...shared.domain.identity import Role
from ...shared.domain.text import storable
from ..application.attempts import AttemptQueries, ClaimAttempt, SaveAnswers, StartAttempt, SubmitAttempt
from ..application.ports import Answer
from ..application.settling import SettleAttempts

router = APIRouter(route_class=GuardedRoute)
STUDENT: tuple[Role, ...] = ("student",)
NO_STORE = {"Cache-Control": "no-store"}


@dataclass(frozen=True)
class AttemptUseCases:
    start: StartAttempt
    claim: ClaimAttempt
    save: SaveAnswers
    submit: SubmitAttempt
    queries: AttemptQueries
    settling: SettleAttempts


def get_use_cases(request: Request) -> AttemptUseCases:
    use_cases: AttemptUseCases = request.app.state.attempts
    return use_cases


UseCases = Annotated[AttemptUseCases, Depends(get_use_cases)]
Text = Annotated[str, AfterValidator(storable)]
WriterToken = Annotated[Text, Field(min_length=1, max_length=200)]


class StartBody(CamelBody):
    device: Annotated[Text, Field(max_length=20)]


class Item(CamelBody):
    number: Annotated[int, Field(ge=1, le=1000)]
    value: Annotated[Text, Field(max_length=MAX_ANSWER)]
    marked_for_review: bool
    seq: Annotated[int, Field(ge=0, le=2**53)]


class SaveBody(CamelBody):
    writer_token: WriterToken
    items: Annotated[list[Item], Field(max_length=40)]


class SubmitBody(CamelBody):
    writer_token: WriterToken


@router.post("/api/my/assignments/{id}/attempts")
@access(STUDENT)
def start_attempt(id: UUID, body: StartBody, use: UseCases, identity: IdentityDep) -> Any:
    return {"attemptId": use.start(identity, id, body.device)}


@router.post("/api/attempts/{id}/claim")
@access(STUDENT)
def claim(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return JSONResponse({"writerToken": use.claim(identity, id)}, headers=NO_STORE)


@router.get("/api/attempts/{id}")
@access(STUDENT)
def room(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.room(identity, id)


@router.get("/api/attempts/{id}/pdf-url")
@access(STUDENT)
def pdf_url(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return JSONResponse(use.queries.pdf_url(identity, id), headers=NO_STORE)


@router.put("/api/attempts/{id}/answers")
@access(STUDENT)
def save_answers(id: UUID, body: SaveBody, use: UseCases, identity: IdentityDep) -> Any:
    answers = [Answer(i.number, i.value, i.marked_for_review, i.seq) for i in body.items]
    return use.save(identity, id, body.writer_token, answers)


@router.post("/api/attempts/{id}/submit")
@access(STUDENT)
def submit(id: UUID, body: SubmitBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.submit(identity, id, body.writer_token)
