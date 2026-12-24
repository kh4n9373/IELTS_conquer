import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Path
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, Field

from ..core.http import (
    Body,
    CommentField,
    Ctx,
    CtxDep,
    GuardedRoute,
    HttpError,
    IdentityDep,
    access,
    storable,
)
from ..grading.release import build_result, build_review, facts_of, is_released, pending
from ..grading.settle import GRACE_SECONDS, settle_attempt, settle_if_due
from ..grading.stats import Cause
from ..shared.domain.identity import Identity, Role
from ..shared.infrastructure.db import Conn, domain_errors, with_identity
from .test_files import URL_SECONDS, unavailable

REQUEUE_AFTER = timedelta(hours=1)  # one safety-net job per test per hour, however often the page polls

router = APIRouter(route_class=GuardedRoute)
STUDENT: tuple[Role, ...] = ("student",)
TEACHER: tuple[Role, ...] = ("teacher",)
BOTH: tuple[Role, ...] = ("student", "teacher")
Text = Annotated[str, AfterValidator(storable)]

QuestionNumber = Annotated[int, Path(ge=1, le=1000)]


class CommentBody(Body):
    text: CommentField


class CauseBody(Body):
    cause: Cause


class StartBody(Body):
    device: Annotated[Text, Field(max_length=20)]


class Item(Body):
    number: Annotated[int, Field(ge=1, le=1000)]
    value: Annotated[Text, Field(max_length=200)]
    markedForReview: bool  # noqa: N815
    seq: Annotated[int, Field(ge=0, le=2**53)]


class SubmitBody(Body):
    writerToken: Annotated[Text, Field(min_length=1, max_length=200)]  # noqa: N815


class SaveBody(Body):
    writerToken: Annotated[Text, Field(min_length=1, max_length=200)]  # noqa: N815
    items: Annotated[list[Item], Field(max_length=40)]


@router.post("/api/my/assignments/{id}/attempts")
@access(STUDENT)
def start_attempt(id: UUID, body: StartBody, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx, domain_errors():
        row = tx.execute(
            "select app.attempt_start(%s, %s, %s) as id", (id, ctx.now(), body.device)
        ).fetchone()
        assert row is not None  # noqa: S101
        return {"attemptId": row["id"]}


@router.post("/api/attempts/{id}/claim")
@access(STUDENT)
def claim(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    settle_if_due(ctx, id)
    with with_identity(ctx.pool, identity) as tx, domain_errors():
        row = tx.execute("select app.attempt_claim(%s, %s) as token", (id, ctx.now())).fetchone()
        assert row is not None  # noqa: S101
        return JSONResponse({"writerToken": row["token"]}, headers={"Cache-Control": "no-store"})


@router.get("/api/attempts/{id}")
@access(STUDENT)
def room(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    settle_if_due(ctx, id)
    with with_identity(ctx.pool, identity) as tx, domain_errors():
        row = tx.execute("select app.attempt_room(%s, %s) as room", (id, ctx.now())).fetchone()
        assert row is not None  # noqa: S101
        return row["room"]


@router.get("/api/attempts/{id}/pdf-url")
@access(STUDENT)
def pdf_url(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx, domain_errors():
        row = tx.execute("select app.attempt_pdf_key(%s, %s) as key", (id, ctx.now())).fetchone()
    assert row is not None  # noqa: S101
    if ctx.store is None:
        raise unavailable()
    try:
        url = ctx.store.signed_url(row["key"], URL_SECONDS)
    except Exception:
        raise unavailable() from None
    return JSONResponse({"url": url, "expiresIn": URL_SECONDS}, headers={"Cache-Control": "no-store"})


@router.put("/api/attempts/{id}/answers")
@access(STUDENT)
def save_answers(id: UUID, body: SaveBody, ctx: CtxDep, identity: IdentityDep) -> Any:
    items = [
        {"number": i.number, "value": i.value, "marked": i.markedForReview, "seq": i.seq} for i in body.items
    ]
    settle_if_due(ctx, id)
    now = ctx.now()
    with with_identity(ctx.pool, identity) as tx, domain_errors():
        row = tx.execute(
            "select app.attempt_save(%s, %s, %s::jsonb, %s, %s) as result",
            (id, body.writerToken, json.dumps(items), now, GRACE_SECONDS),
        ).fetchone()
    assert row is not None  # noqa: S101
    result = row["result"]
    if result["status"] == "superseded":
        raise HttpError(409, "stale_device")
    late = result["late"] > 0
    return {
        "accepted": [] if late else [{"number": i["number"], "seq": i["seq"]} for i in items],
        "late": [i["number"] for i in items] if late else [],
        "serverNow": now,
    }


def _state(ctx: Ctx, identity: Identity, id: UUID) -> dict[str, Any]:
    with with_identity(ctx.pool, identity) as tx:
        row = tx.execute("select status, finalized_at from attempts where id = %s", (id,)).fetchone()
    if row is None:
        raise HttpError(404, "not_found")
    return row


@router.post("/api/attempts/{id}/submit")
@access(STUDENT)
def submit(id: UUID, body: SubmitBody, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx, domain_errors():
        tx.execute("select app.attempt_assert_active(%s)", (id,))  # 404 not own, 403 removed
        held = tx.execute("select writer_token from attempts where id = %s", (id,)).fetchone()
    if held is None or held["writer_token"] != body.writerToken:
        raise HttpError(409, "stale_device")
    settle_if_due(ctx, id)
    settle_attempt(ctx, id, source="student")
    state = _state(ctx, identity, id)
    return {"status": state["status"], "finalizedAt": state["finalized_at"]}


def _result_row(ctx: Ctx, identity: Identity, id: UUID) -> dict[str, Any]:
    cutoff = ctx.now() - timedelta(seconds=GRACE_SECONDS)
    with ctx.pool.connection() as conn:
        found = conn.execute("select app.attempt_result_row(%s, %s) as row", (id, cutoff)).fetchone()
    assert found is not None  # noqa: S101
    row = found["row"]
    if row is None:
        raise HttpError(404, "not_found")
    owner = row["studentId"] if identity.role == "student" else row["teacherId"]
    if str(owner) != str(identity.user_id):
        raise HttpError(404, "not_found")
    return dict(row)


def _feedback(ctx: Ctx, id: UUID) -> list[dict[str, Any]]:
    """Only after the caller has checked ownership and release."""
    with ctx.pool.connection() as conn:
        found = conn.execute("select app.attempt_feedback(%s) as f", (id,)).fetchone()
    assert found is not None  # noqa: S101
    return list(found["f"])


@router.get("/api/attempts/{id}/result")
@access(BOTH)
def result(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    _result_row(ctx, identity, id)  # ownership first: settling must not reveal anything to strangers
    settle_if_due(ctx, id)
    row = _result_row(ctx, identity, id)
    student = identity.role == "student"
    released = is_released(facts_of(row), ctx.now())
    if row["run"] is None or (student and not released):
        body = pending(row, student=student)
    else:
        body = build_result(row, released=released, feedback=_feedback(ctx, id))
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@router.get("/api/attempts/{id}/review")
@access(BOTH)
def review(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    """Questions with explanations, comments and causes. Same gate as `result`: nothing before release."""
    _result_row(ctx, identity, id)
    settle_if_due(ctx, id)
    row = _result_row(ctx, identity, id)
    student = identity.role == "student"
    released = is_released(facts_of(row), ctx.now())
    if row["run"] is None or (student and not released):
        return JSONResponse(pending(row, student=student), headers={"Cache-Control": "no-store"})
    with ctx.pool.connection() as conn:
        found = conn.execute("select app.attempt_review_row(%s) as r", (id,)).fetchone()
        assert found is not None  # noqa: S101
        data = found["r"]
        questions = data["questions"]
        missing = any(q["prompt"].strip() and q["hasKey"] and q["explanation"] is None for q in questions)
        last = data["lastJobAt"]
        cooled = last is None or datetime.fromisoformat(last) < ctx.now() - REQUEUE_AFTER
        generating = data["jobActive"]
        if missing and not generating and cooled:
            # Safety net: a failed or never-queued job is retried when someone reads it, once per cooldown.
            conn.execute("select app.explain_enqueue(%s)", (data["testId"],))
            generating = True
    name = None if student else _student_name(ctx, identity, id)
    body = build_review(
        row, data, generating=generating, released=released, feedback=_feedback(ctx, id), student_name=name
    )
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


def _student_name(ctx: Ctx, identity: Identity, id: UUID) -> str:
    with with_identity(ctx.pool, identity) as tx:
        row = tx.execute(
            """select u.display_name from attempts a join users u on u.id = a.student_id
               where a.id = %s""",
            (id,),
        ).fetchone()
    assert row is not None  # noqa: S101
    return str(row["display_name"])


def _check_question(tx: Conn, id: UUID, number: int) -> None:
    """Feedback goes only on a question of a finished attempt."""
    row = tx.execute(
        """select a.status, exists (select 1 from assignments g join questions q on q.test_id = g.test_id
                                    where g.id = a.assignment_id and q.number = %s) as known
           from attempts a where a.id = %s""",
        (number, id),
    ).fetchone()
    if row is None:
        raise HttpError(404, "not_found")
    if row["status"] == "in_progress":
        raise HttpError(409, "attempt_not_final")
    if not row["known"]:
        raise HttpError(400, "invalid_input")


@router.put("/api/attempts/{id}/comments/{number}")
@access(TEACHER)
def save_comment(
    id: UUID, number: QuestionNumber, body: CommentBody, ctx: CtxDep, identity: IdentityDep
) -> Any:
    _state(ctx, identity, id)  # ownership first: settling must not reveal anything to strangers
    settle_if_due(ctx, id)
    now = ctx.now()
    with with_identity(ctx.pool, identity) as tx:
        _check_question(tx, id, number)
        tx.execute(
            """insert into attempt_comments (attempt_id, teacher_id, question_number, body, updated_at)
               values (%s, %s, %s, %s, %s)
               on conflict (attempt_id, question_number)
               do update set body = excluded.body, updated_at = excluded.updated_at""",
            (id, identity.user_id, number, body.text, now),
        )
    return {"number": number, "comment": body.text, "updatedAt": now.astimezone(UTC).isoformat()}


@router.delete("/api/attempts/{id}/comments/{number}", status_code=204)
@access(TEACHER)
def delete_comment(id: UUID, number: QuestionNumber, ctx: CtxDep, identity: IdentityDep) -> None:
    _state(ctx, identity, id)
    settle_if_due(ctx, id)
    with with_identity(ctx.pool, identity) as tx:
        _check_question(tx, id, number)
        tx.execute(
            "delete from attempt_comments where attempt_id = %s and question_number = %s", (id, number)
        )


def _check_wrong(tx: Conn, id: UUID, number: int) -> None:
    """A cause goes only on a question that the latest grading marks wrong. A blank answer is wrong."""
    _check_question(tx, id, number)
    row = tx.execute(
        """select i.correct from keys.grading_runs r
           left join keys.grading_items i on i.run_id = r.id and i.question_number = %s
           where r.attempt_id = %s order by r.run desc limit 1""",
        (number, id),
    ).fetchone()
    if row is None or row["correct"] is not False:
        raise HttpError(409, "question_correct")


@router.put("/api/attempts/{id}/causes/{number}")
@access(TEACHER)
def save_cause(id: UUID, number: QuestionNumber, body: CauseBody, ctx: CtxDep, identity: IdentityDep) -> Any:
    _state(ctx, identity, id)
    settle_if_due(ctx, id)
    with with_identity(ctx.pool, identity) as tx:
        _check_wrong(tx, id, number)
        tx.execute(
            """insert into attempt_error_causes (attempt_id, teacher_id, question_number, cause, updated_at)
               values (%s, %s, %s, %s, %s)
               on conflict (attempt_id, question_number)
               do update set cause = excluded.cause, updated_at = excluded.updated_at""",
            (id, identity.user_id, number, body.cause, ctx.now()),
        )
    return {"number": number, "cause": body.cause}


@router.delete("/api/attempts/{id}/causes/{number}", status_code=204)
@access(TEACHER)
def delete_cause(id: UUID, number: QuestionNumber, ctx: CtxDep, identity: IdentityDep) -> None:
    _state(ctx, identity, id)
    settle_if_due(ctx, id)
    with with_identity(ctx.pool, identity) as tx:
        _check_wrong(tx, id, number)
        tx.execute(
            "delete from attempt_error_causes where attempt_id = %s and question_number = %s", (id, number)
        )
