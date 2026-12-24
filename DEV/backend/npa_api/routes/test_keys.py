import tempfile
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator

from ..core.http import CtxDep
from ..exams.key_import import KeyLine, apply_drafts, parse_key_lines, pdf_lines
from ..exams.keys import draft_version, normalize_answers, parse_pasted_key, upsert_items
from ..exams.pdf import PdfRejected
from ..grading.regrade import key_history, regrade_test
from ..shared.api.http import GuardedRoute, HttpError, IdentityDep, access, not_found
from ..shared.application.fields import Body
from ..shared.infrastructure.db import Conn, with_identity, write_audit
from .tests import TEACHER, TEST_COLUMNS, VISIBLE_JOB, blockers_of, lock_test, public

router = APIRouter(route_class=GuardedRoute)

MAX_QUESTIONS = 200
Number = Annotated[int, Field(ge=1, le=MAX_QUESTIONS)]
INVALID = HttpError(400, "invalid_input")


class KeyItemBody(Body):
    number: Number
    answers: Annotated[list[str], Field(max_length=100)]


class KeyItemsBody(Body):
    items: Annotated[list[KeyItemBody], Field(min_length=1, max_length=MAX_QUESTIONS)] | None = None
    pasted: Annotated[str, Field(min_length=1, max_length=20_000)] | None = None

    @model_validator(mode="after")
    def exactly_one(self) -> "KeyItemsBody":
        if (self.items is None) == (self.pasted is None):
            raise ValueError("send items or pasted, not both")
        return self


class ReviewBody(Body):
    """Each number comes with the answers the teacher saw, so a changed row is never approved."""

    items: Annotated[list[KeyItemBody], Field(min_length=1, max_length=MAX_QUESTIONS)]


class CorrectionBody(Body):
    baseVersion: Annotated[int, Field(ge=1)]  # noqa: N815
    items: Annotated[list[KeyItemBody], Field(min_length=1, max_length=MAX_QUESTIONS)]


def parse_items(body: KeyItemsBody | CorrectionBody) -> dict[int, list[str]]:
    try:
        if isinstance(body, KeyItemsBody) and body.pasted is not None:
            return parse_pasted_key(body.pasted)
        assert body.items is not None  # noqa: S101
        parsed = {i.number: normalize_answers(i.answers) for i in body.items}
        if len(parsed) != len(body.items):
            raise ValueError("repeated number")
        return parsed
    except ValueError as err:
        raise INVALID from err


def question_numbers(tx: Conn, test_id: UUID) -> set[int]:
    rows = tx.execute("select number from questions where test_id = %s", (test_id,)).fetchall()
    return {r["number"] for r in rows}


def load_key(tx: Conn, test_id: UUID) -> dict[str, Any]:
    version = draft_version(tx, test_id, create=False)
    if version is None:
        return {"version": None, "approvedAt": None, "items": []}
    items = tx.execute(
        """select question_number as number, answers, origin, flagged, note,
                  reviewed_at is not null as reviewed, reviewed_at as "reviewedAt",
                  source_page as "sourcePage", source_bbox as "sourceBbox"
           from keys.answer_key_items where version_id = %s order by question_number""",
        (version["id"],),
    ).fetchall()
    return {"version": version["version"], "approvedAt": version["approvedAt"], "items": items}


def key_scan_status(tx: Conn, test_id: UUID) -> dict[str, Any] | None:
    """State and fixed error code only: never OCR text, provider ids or lease data."""
    return tx.execute(
        f"""select j.state, j.error_code as "errorCode"
            from ocr_jobs j join test_assets a on a.id = j.asset_id
            where a.test_id = %s and a.kind = 'key_source' and {VISIBLE_JOB}
            order by j.created_at desc limit 1""",  # noqa: S608
        (test_id,),
    ).fetchone()


def scan_active(tx: Conn, test_id: UUID) -> bool:
    """Only an approved file's job can run. Stray rows on an unapproved file block nothing."""
    return (
        tx.execute(
            """select 1 from ocr_jobs j join test_assets a on a.id = j.asset_id
               where a.test_id = %s and a.kind = 'key_source' and a.ocr_approved_at is not null
                 and j.state in ('queued', 'running')
               limit 1""",
            (test_id,),
        ).fetchone()
        is not None
    )


def key_source_summary(tx: Conn, test_id: UUID) -> dict[str, Any] | None:
    """What the page needs about the file. `revision` is the asset id; the storage key stays here."""
    return tx.execute(
        """select kind, page_count as "pageCount", has_text_layer as "hasTextLayer",
                  id::text as revision
           from test_assets where test_id = %s and kind = 'key_source'""",
        (test_id,),
    ).fetchone()


@router.get("/api/tests/{id}/key")
@access(TEACHER)
def get_key(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx:
        # A file swap holds this row for update, so items and revision always describe the same file.
        if tx.execute("select 1 from tests where id = %s for share", (id,)).fetchone() is None:
            raise not_found()
        return {**load_key(tx, id), "scan": key_scan_status(tx, id), "source": key_source_summary(tx, id)}


@router.put("/api/tests/{id}/key/items")
@access(TEACHER)
def put_key_items(id: UUID, body: KeyItemsBody, ctx: CtxDep, identity: IdentityDep) -> Any:
    items = parse_items(body)
    with with_identity(ctx.pool, identity) as tx:
        lock_test(tx, id, draft=True)
        if not set(items) <= question_numbers(tx, id):
            raise INVALID
        version = draft_version(tx, id, create=True)
        assert version is not None  # noqa: S101
        upsert_items(tx, version["id"], items, "manual")
        # Numbers and counts only: admins can read the audit log but must not see answers.
        write_audit(
            tx,
            action="key.update",
            entity="test",
            entity_id=id,
            after={"questions": sorted(items), "count": len(items)},
        )
        return load_key(tx, id)


@router.post("/api/tests/{id}/key/review")
@access(TEACHER)
def review_key(id: UUID, body: ReviewBody, ctx: CtxDep, identity: IdentityDep) -> Any:
    seen = {item.number: item.answers for item in body.items}
    if len(seen) != len(body.items):
        raise INVALID
    numbers = sorted(seen)
    with with_identity(ctx.pool, identity) as tx:
        lock_test(tx, id, draft=True)
        version = draft_version(tx, id, create=False)
        if version is None:
            raise INVALID
        if scan_active(tx, id):
            raise HttpError(409, "ocr_in_progress")
        rows = tx.execute(
            """select question_number, answers from keys.answer_key_items
               where version_id = %s and question_number = any(%s)""",
            (version["id"], numbers),
        ).fetchall()
        stored = {r["question_number"]: r["answers"] for r in rows}
        if stored.keys() != seen.keys():
            raise INVALID
        if stored != seen:
            raise HttpError(409, "key_changed")  # nothing was written: no partial review
        tx.execute(
            """update keys.answer_key_items
               set reviewed_at = %s, reviewed_by = %s, flagged = false
               where version_id = %s and question_number = any(%s)""",
            (ctx.now(), identity.user_id, version["id"], numbers),
        )
        write_audit(
            tx,
            action="key.review",
            entity="test",
            entity_id=id,
            after={"questions": numbers, "count": len(numbers)},
        )
        return load_key(tx, id)


def key_source(tx: Conn, test_id: UUID) -> dict[str, Any]:
    asset = tx.execute(
        """select id, storage_key, has_text_layer from test_assets
           where test_id = %s and kind = 'key_source'""",
        (test_id,),
    ).fetchone()
    if asset is None:
        raise HttpError(409, "key_source_missing")
    return asset


def read_key_lines(ctx: CtxDep, storage_key: str) -> list[KeyLine]:
    if ctx.store is None:
        raise HttpError(503, "storage_unavailable")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "key.pdf"
        try:
            ctx.store.get(storage_key, path)
        except Exception:
            raise HttpError(503, "storage_unavailable") from None
        try:
            return pdf_lines(path)
        except PdfRejected as err:
            raise HttpError(422, err.code) from err


@router.post("/api/tests/{id}/key/import")
@access(TEACHER)
def import_key(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx:
        lock_test(tx, id, draft=True)
        asset = key_source(tx, id)
        if asset["has_text_layer"] is not True:
            raise HttpError(409, "key_no_text_layer")
    # The file is read outside the transaction so a slow download never holds the test lock.
    drafts = parse_key_lines(read_key_lines(ctx, asset["storage_key"]))
    with with_identity(ctx.pool, identity) as tx:
        lock_test(tx, id, draft=True)
        if key_source(tx, id)["id"] != asset["id"]:
            raise HttpError(409, "key_source_changed")
        counts, conflicts = apply_drafts(tx, id, drafts, "text_layer")
        # Counts only: admins can read the audit log but must not see answers.
        write_audit(tx, action="key.import", entity="test", entity_id=id, after=counts)
    return {**counts, "conflicts": conflicts}


@router.post("/api/tests/{id}/key/scan", status_code=202)
@access(TEACHER)
def scan_key(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx:
        test = lock_test(tx, id, draft=True)
        asset = key_source(tx, id)
        if asset["has_text_layer"] is not False:
            raise HttpError(409, "key_has_text_layer")
        if scan_active(tx, id):
            raise HttpError(409, "ocr_in_progress")
        # A new row, not a reset: a stale worker's fence on the old id can then never match.
        tx.execute("delete from ocr_jobs where asset_id = %s", (asset["id"],))
        # This click is the recorded permission to send this exact stored file to OCR.
        tx.execute(
            "update test_assets set ocr_approved_at = %s, ocr_approved_by = %s where id = %s",
            (ctx.now(), identity.user_id, asset["id"]),
        )
        tx.execute(
            "insert into ocr_jobs (asset_id, teacher_id) values (%s, %s)", (asset["id"], test["teacher_id"])
        )
        write_audit(tx, action="key.scan", entity="test", entity_id=id, after={"ocrApproved": True})
    return {"state": "queued", "errorCode": None}


@router.post("/api/tests/{id}/publish")
@access(TEACHER)
def publish_test(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx:
        lock_test(tx, id, draft=True)
        blockers = blockers_of(tx, id)
        if blockers:
            return JSONResponse({"error": "not_ready", "blockers": blockers}, status_code=409)
        version = draft_version(tx, id, create=False)
        assert version is not None  # noqa: S101  # a ready test has a full key
        tx.execute(
            "update keys.answer_key_versions set approved_at = %s, approved_by = %s where id = %s",
            (ctx.now(), identity.user_id, version["id"]),
        )
        row = tx.execute(
            f"update tests set status = 'published', published_at = %s where id = %s returning {TEST_COLUMNS}",  # noqa: E501, S608
            (ctx.now(), id),
        ).fetchone()
        count = tx.execute("select count(*) as n from questions where test_id = %s", (id,)).fetchone()
        write_audit(
            tx,
            action="test.publish",
            entity="test",
            entity_id=id,
            after={"keyVersion": version["version"], "questions": count["n"] if count else 0},
        )
        return row


@router.post("/api/tests/{id}/archive")
@access(TEACHER)
def archive_test(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx:
        test = lock_test(tx, id)
        if test["status"] == "archived":
            return public(test)
        if test["status"] != "published":
            raise HttpError(409, "test_not_published")
        row = tx.execute(
            f"update tests set status = 'archived' where id = %s returning {TEST_COLUMNS}",  # noqa: S608
            (id,),
        ).fetchone()
        write_audit(tx, action="test.archive", entity="test", entity_id=id, before={"status": "published"})
        return row


@router.post("/api/tests/{id}/key/corrections")
@access(TEACHER)
def correct_key(id: UUID, body: CorrectionBody, ctx: CtxDep, identity: IdentityDep) -> Any:
    """A new approved key version, and every finished attempt graded with it, all or nothing."""
    items = parse_items(body)
    # The second connection is taken before any lock: submits waiting for the test row hold connections,
    # so asking the pool for one later could wait forever.
    with ctx.pool.connection() as plain, with_identity(ctx.pool, identity) as tx:
        test = lock_test(tx, id)
        if test["status"] == "draft":
            raise HttpError(409, "test_not_published")
        if not set(items) <= question_numbers(tx, id):
            raise INVALID
        current = draft_version(tx, id, create=False)
        assert current is not None  # noqa: S101  # a published test has an approved key
        if current["version"] != body.baseVersion:
            raise HttpError(409, "key_changed")
        stored = {i["number"]: i["answers"] for i in load_key(tx, id)["items"]}
        changes = {n: answers for n, answers in items.items() if stored.get(n) != answers}
        if not changes:
            raise HttpError(409, "key_unchanged")
        numbers = sorted(changes)
        version = tx.execute(
            """insert into keys.answer_key_versions (test_id, teacher_id, version)
               values (%s, %s, %s) returning id, version""",
            (id, test["teacher_id"], current["version"] + 1),
        ).fetchone()
        assert version is not None  # noqa: S101
        tx.execute(
            """insert into keys.answer_key_items (version_id, teacher_id, question_number, answers, origin,
                 flagged, note, source_page, source_bbox, reviewed_at, reviewed_by)
               select %s, teacher_id, question_number, answers, origin,
                 flagged, note, source_page, source_bbox, reviewed_at, reviewed_by
               from keys.answer_key_items where version_id = %s""",
            (version["id"], current["id"]),
        )
        upsert_items(tx, version["id"], changes, "manual")
        tx.execute(
            """update keys.answer_key_items set reviewed_at = %s, reviewed_by = %s, flagged = false
               where version_id = %s and question_number = any(%s)""",
            (ctx.now(), identity.user_id, version["id"], numbers),
        )
        # Approval comes last: it freezes the version.
        tx.execute(
            "update keys.answer_key_versions set approved_at = %s, approved_by = %s where id = %s",
            (ctx.now(), identity.user_id, version["id"]),
        )
        regraded, changed = regrade_test(tx, plain, id, version["id"], ctx.now())
        # Explanations of the corrected questions are rewritten in the background.
        tx.execute(
            """insert into explain_jobs (test_id, teacher_id)
               select %s, %s where exists (select 1 from assignments where test_id = %s)
               on conflict (test_id) where state in ('queued', 'running') do nothing""",
            (id, identity.user_id, id),
        )
        # Numbers and counts only: admins can read the audit log but must not see answers.
        write_audit(
            tx,
            action="key.correct",
            entity="test",
            entity_id=id,
            after={
                "questions": numbers,
                "count": len(numbers),
                "fromVersion": current["version"],
                "toVersion": version["version"],
                "regraded": regraded,
                "scoreChanged": changed,
            },
        )
    return {"version": version["version"], "regraded": regraded, "scoreChanged": changed}


@router.get("/api/tests/{id}/key/history")
@access(TEACHER)
def get_key_history(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx:
        # A correction holds this row for update, so the parts below describe the same moment.
        if tx.execute("select 1 from tests where id = %s for share", (id,)).fetchone() is None:
            raise not_found()
        return key_history(tx, id)
