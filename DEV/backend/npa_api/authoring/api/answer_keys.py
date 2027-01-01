"""Answer key endpoints (Bảng đáp án): read the request, call one use case, return its answer."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import Field, model_validator

from ...shared.api.http import GuardedRoute, HttpError, IdentityDep, access
from ...shared.application.fields import Body, CamelBody
from ..application.answer_keys import ImportKey, KeyQueries, ReviewAnswers, ScanKey, TypeAnswers
from ..application.key_corrections import CorrectAnswerKey, CorrectionHistory
from ..application.structure import SaveNumber
from ..domain.answer_key import normalize_answers, parse_pasted_key
from .tests import TEACHER

router = APIRouter(route_class=GuardedRoute)
MAX_QUESTIONS = 200


@dataclass(frozen=True)
class KeyUseCases:
    type_answers: TypeAnswers
    review: ReviewAnswers
    import_file: ImportKey
    scan: ScanKey
    queries: KeyQueries
    correct: CorrectAnswerKey
    history: CorrectionHistory


def get_use_cases(request: Request) -> KeyUseCases:
    use_cases: KeyUseCases = request.app.state.answer_keys
    return use_cases


UseCases = Annotated[KeyUseCases, Depends(get_use_cases)]


class KeyItemBody(Body):
    number: Annotated[int, Field(ge=1, le=MAX_QUESTIONS)]
    answers: Annotated[list[str], Field(max_length=100)]


class DraftItemBody(KeyItemBody):
    """`id` is the question the teacher saw, whatever its number is now. Pages opened before it existed send
    none."""

    id: Annotated[UUID, Field(strict=False)] | None = None


KeyItems = Annotated[list[KeyItemBody], Field(min_length=1, max_length=MAX_QUESTIONS)]
DraftItems = Annotated[list[DraftItemBody], Field(min_length=1, max_length=MAX_QUESTIONS)]


class TypedBody(Body):
    items: DraftItems | None = None
    pasted: Annotated[str, Field(min_length=1, max_length=20_000)] | None = None
    save: SaveNumber | None = None

    @model_validator(mode="after")
    def exactly_one(self) -> "TypedBody":
        if (self.items is None) == (self.pasted is None):
            raise ValueError("send items or pasted, not both")
        return self


class ReviewBody(Body):
    """Each number comes with the answers the teacher saw, so a changed row is never approved.
    `save` comes with one approved question, `all` with the button that approves all of them."""

    items: DraftItems
    save: SaveNumber | None = None
    all: SaveNumber | None = None


class ImportBody(Body):
    """`keep`: the questions whose answer was typed on this page and is not known to be saved."""

    keep: Annotated[list[Annotated[UUID, Field(strict=False)]], Field(max_length=MAX_QUESTIONS)] = []


class CorrectionBody(CamelBody):
    base_version: Annotated[int, Field(ge=1)]
    items: KeyItems


def by_number(items: Sequence[KeyItemBody]) -> dict[int, list[str]]:
    """The answers exactly as sent."""
    found = {item.number: item.answers for item in items}
    if len(found) != len(items):
        raise HttpError(400, "invalid_input")
    return found


def ids_of(items: list[DraftItemBody]) -> dict[int, UUID]:
    return {item.number: item.id for item in items if item.id is not None}


def typed_answers(items: Sequence[KeyItemBody] | None, pasted: str | None = None) -> dict[int, list[str]]:
    try:
        if pasted is not None:
            return parse_pasted_key(pasted)
        return {number: normalize_answers(answers) for number, answers in by_number(items or []).items()}
    except ValueError as err:
        raise HttpError(400, "invalid_input") from err


@router.get("/api/tests/{id}/key")
@access(TEACHER)
def get_key(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.one(identity, id)


@router.put("/api/tests/{id}/key/items")
@access(TEACHER)
def put_key_items(id: UUID, body: TypedBody, use: UseCases, identity: IdentityDep) -> Any:
    ids = None if body.items is None else ids_of(body.items)
    return use.type_answers(identity, id, typed_answers(body.items, body.pasted), body.save, ids)


@router.post("/api/tests/{id}/key/review")
@access(TEACHER)
def review_key(id: UUID, body: ReviewBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.review(identity, id, by_number(body.items), ids_of(body.items), body.save, body.all)


@router.post("/api/tests/{id}/key/import")
@access(TEACHER)
def import_key(id: UUID, use: UseCases, identity: IdentityDep, body: ImportBody | None = None) -> Any:
    return use.import_file(identity, id, () if body is None else body.keep)


@router.post("/api/tests/{id}/key/scan", status_code=202)
@access(TEACHER)
def scan_key(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.scan(identity, id)


@router.post("/api/tests/{id}/key/corrections")
@access(TEACHER)
def correct_key(id: UUID, body: CorrectionBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.correct(identity, id, body.base_version, typed_answers(body.items))


@router.get("/api/tests/{id}/key/history")
@access(TEACHER)
def get_key_history(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.history(identity, id)
