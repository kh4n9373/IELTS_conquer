"""The `panxg-exam/v1` format and the import endpoints."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse
from pydantic import Field

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import Body
from ..application.exam_import import GUIDE, MAX_JSON_BYTES, json_schema
from ..application.import_questions import ImportQuestions, import_report
from .tests import TEACHER

router = APIRouter(route_class=GuardedRoute)


def get_import_questions(request: Request) -> ImportQuestions:
    use_case: ImportQuestions = request.app.state.import_questions
    return use_case


class ImportBody(Body):
    json_text: Annotated[str, Field(max_length=MAX_JSON_BYTES, alias="json")]


@router.get("/api/exam-schema/v1/ai-guide.md")
@access(TEACHER)
def ai_guide(identity: IdentityDep) -> Any:
    return PlainTextResponse(GUIDE.read_text("utf-8"), media_type="text/markdown; charset=utf-8")


@router.get("/api/exam-schema/v1/schema.json")
@access(TEACHER)
def schema_json(identity: IdentityDep) -> Any:
    return json_schema()


@router.post("/api/tests/import/validate")
@access(TEACHER)
def validate_import(body: ImportBody, identity: IdentityDep) -> Any:
    return import_report(body.json_text)


@router.post("/api/tests/{id}/import")
@access(TEACHER)
def import_into(
    id: UUID,
    body: ImportBody,
    import_questions: Annotated[ImportQuestions, Depends(get_import_questions)],
    identity: IdentityDep,
) -> Any:
    return import_questions(identity, id, body.json_text)
