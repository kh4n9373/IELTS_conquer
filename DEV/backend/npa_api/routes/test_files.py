"""PDF upload and signed download. The body is untrusted: authorize and check the test first."""

import logging
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ..authoring.application.tests import lock_draft, lock_test
from ..authoring.infrastructure.tests import PostgresTests
from ..core.http import CtxDep
from ..exams.image import IMAGE_FORMATS, replace_with_pdf
from ..exams.pdf import PdfInfo, PdfRejected, inspect_pdf
from ..shared.api.http import GuardedRoute, HttpError, IdentityDep, access, not_found
from ..shared.application.files import FileStore
from ..shared.domain.identity import Role
from ..shared.infrastructure.db import with_identity, write_audit

log = logging.getLogger("npa.files")
router = APIRouter(route_class=GuardedRoute)
TEACHER: tuple[Role, ...] = ("teacher",)

MAX_BYTES = 30 * 1024 * 1024
URL_SECONDS = 300
Kind = Literal["student_pdf", "key_source"]


def unavailable() -> HttpError:
    return HttpError(503, "storage_unavailable")


async def receive_body(request: Request, path: Path) -> int:
    """Streams the body to `path`, stopping at the limit even if Content-Length is missing or false."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BYTES:
        raise HttpError(413, "file_too_large")
    size = 0
    with path.open("wb") as out:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BYTES:
                raise HttpError(413, "file_too_large")
            await run_in_threadpool(out.write, chunk)
    return size


def check_draft(ctx: CtxDep, identity: IdentityDep, test_id: UUID) -> None:
    with with_identity(ctx.pool, identity) as tx:
        lock_draft(PostgresTests(tx), test_id)


def commit_asset(
    ctx: CtxDep,
    identity: IdentityDep,
    test_id: UUID,
    kind: Kind,
    key: str,
    size: int,
    info: PdfInfo,
    process: bool = False,
) -> str | None:
    """Swaps the asset row of this kind in one transaction. Returns the old storage key."""
    with with_identity(ctx.pool, identity) as tx:
        test = lock_draft(PostgresTests(tx), test_id)
        old = tx.execute(
            "delete from test_assets where test_id = %s and kind = %s returning storage_key", (test_id, kind)
        ).fetchone()
        asset = tx.execute(
            """insert into test_assets
                 (test_id, teacher_id, kind, storage_key, sha256, byte_size, page_count, has_text_layer)
               values (%s, %s, %s, %s, %s, %s, %s, %s) returning id""",
            (test_id, test.teacher_id, kind, key, info.sha256, size, info.page_count, info.has_text_layer),
        ).fetchone()
        assert asset is not None  # noqa: S101
        # Only an upload sent with `process` queues work: the new row has no approval, whatever the
        # old file had. That request is the recorded permission to send this exact file to OCR and its
        # text to the question parser.
        after: dict[str, Any] = {"kind": kind, "size": size, "pageCount": info.page_count}
        if kind == "student_pdf":
            after["sha256"] = info.sha256
            if process:
                tx.execute(
                    "update test_assets set ocr_approved_at = %s, ocr_approved_by = %s where id = %s",
                    (ctx.now(), identity.user_id, asset["id"]),
                )
                tx.execute(
                    "insert into ocr_jobs (asset_id, teacher_id) values (%s, %s)",
                    (asset["id"], test.teacher_id),
                )
                after["ocrApproved"] = True
        else:
            # Regions point into the old file, and imported drafts came from it, so unreviewed ones
            # must be checked again. Approved versions are immutable and are left alone.
            tx.execute(
                """update keys.answer_key_items i
                   set source_page = null, source_bbox = null,
                       flagged = i.flagged or (i.origin <> 'manual' and i.reviewed_at is null)
                   from keys.answer_key_versions v
                   where v.id = i.version_id and v.test_id = %s and v.approved_at is null
                     and (i.source_page is not null or i.source_bbox is not null
                          or (i.origin <> 'manual' and i.reviewed_at is null))""",
                (test_id,),
            )
        write_audit(tx, action="test.asset_upload", entity="test", entity_id=test_id, after=after)
    return None if old is None else str(old["storage_key"])


def forget(store: FileStore, key: str, test_id: UUID, kind: str) -> None:
    try:
        store.delete(key)
    except Exception as err:
        # Only identifiers the API already exposes are logged; the key and endpoint are not.
        log.warning("Object cleanup failed for test %s (%s): %s", test_id, kind, type(err).__name__)


async def upload(
    request: Request, ctx: CtxDep, identity: IdentityDep, test_id: UUID, kind: Kind, process: bool = False
) -> Any:
    await run_in_threadpool(check_draft, ctx, identity, test_id)
    store = ctx.store
    if store is None:
        raise unavailable()
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    is_image = kind == "key_source" and media_type in IMAGE_FORMATS
    if media_type != "application/pdf" and not is_image:
        raise HttpError(415, "not_pdf")

    handle, name = tempfile.mkstemp(suffix=".pdf")
    os.close(handle)
    path = Path(name)
    key = f"tests/{test_id}/{uuid.uuid4()}.pdf"
    stored = False
    try:
        size = await receive_body(request, path)
        try:
            if is_image:
                await run_in_threadpool(replace_with_pdf, path, media_type)
                size = path.stat().st_size
                if size > MAX_BYTES:
                    raise HttpError(413, "file_too_large")
            info = await run_in_threadpool(inspect_pdf, path)
        except PdfRejected as err:
            raise HttpError(422, err.code) from err
        try:
            await run_in_threadpool(store.put, key, path)
        except Exception:
            # The client's error text holds the storage key, so it must not reach the crash log.
            raise unavailable() from None
        stored = True
        old_key = await run_in_threadpool(
            commit_asset, ctx, identity, test_id, kind, key, size, info, process
        )
        stored = False
    finally:
        path.unlink(missing_ok=True)
        if stored:
            await run_in_threadpool(forget, store, key, test_id, kind)
    if old_key is not None:
        await run_in_threadpool(forget, store, old_key, test_id, kind)
    return {"kind": kind, "pageCount": info.page_count, "hasTextLayer": info.has_text_layer, "byteSize": size}


@router.put("/api/tests/{id}/pdf")
@access(TEACHER)
async def put_pdf(
    id: UUID, request: Request, ctx: CtxDep, identity: IdentityDep, process: bool = False
) -> Any:
    return await upload(request, ctx, identity, id, "student_pdf", process)


@router.put("/api/tests/{id}/key-source")
@access(TEACHER)
async def put_key_source(id: UUID, request: Request, ctx: CtxDep, identity: IdentityDep) -> Any:
    return await upload(request, ctx, identity, id, "key_source")


def signed_asset(
    ctx: CtxDep, identity: IdentityDep, test_id: UUID, kind: Kind, revision: UUID | None = None
) -> Any:
    with with_identity(ctx.pool, identity) as tx:
        if tx.execute("select 1 from tests where id = %s", (test_id,)).fetchone() is None:
            raise not_found()
        if ctx.store is None:
            raise unavailable()
        asset = tx.execute(
            "select id, storage_key from test_assets where test_id = %s and kind = %s", (test_id, kind)
        ).fetchone()
    if asset is None:
        raise not_found()
    if revision is not None and asset["id"] != revision:
        raise HttpError(409, "key_source_changed")
    try:
        url = ctx.store.signed_url(asset["storage_key"], URL_SECONDS)
    except Exception:
        raise unavailable() from None
    return JSONResponse({"url": url, "expiresIn": URL_SECONDS}, headers={"Cache-Control": "no-store"})


@router.get("/api/tests/{id}/pdf-url")
@access(TEACHER)
def pdf_url(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    return signed_asset(ctx, identity, id, "student_pdf")


@router.get("/api/tests/{id}/key-source-url")
@access(TEACHER)
def key_source_url(id: UUID, ctx: CtxDep, identity: IdentityDep, revision: UUID | None = None) -> Any:
    """This file holds answers: the URL and storage key are never logged. With `revision`, a file
    replaced since the caller read its key is refused, so old boxes are never drawn on a new file."""
    return signed_asset(ctx, identity, id, "key_source", revision)


@router.post("/api/tests/{id}/ocr")
@access(TEACHER)
def retry_ocr(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx:
        test = lock_test(PostgresTests(tx), id)
        if test.status == "archived":
            raise HttpError(409, "test_locked")
        asset = tx.execute(
            "select id, ocr_approved_at from test_assets where test_id = %s and kind = 'student_pdf'", (id,)
        ).fetchone()
        if asset is None:
            raise not_found()
        if asset["ocr_approved_at"] is None:
            raise HttpError(409, "ocr_not_retryable")  # a retry never creates an unapproved job
        job = tx.execute(
            "select id, state from ocr_jobs where asset_id = %s order by created_at desc limit 1 for update",
            (asset["id"],),
        ).fetchone()
        if job is None or job["state"] != "failed":
            raise HttpError(409, "ocr_not_retryable")
        # A new row, not a reset: a stale worker's fence on the old id can then never match.
        tx.execute("delete from ocr_jobs where id = %s", (job["id"],))
        tx.execute(
            "insert into ocr_jobs (asset_id, teacher_id) values (%s, %s)", (asset["id"], test.teacher_id)
        )
        write_audit(tx, action="test.ocr_retry", entity="test", entity_id=id)
    return {"state": "queued", "errorCode": None}
