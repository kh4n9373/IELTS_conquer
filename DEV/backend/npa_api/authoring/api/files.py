"""PDF upload and signed download. The body is untrusted: the test is checked before it is read."""

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ...shared.api.http import GuardedRoute, HttpError, IdentityDep, access
from ..application.files import FileUrl, RetryOcr, Upload, UploadFile
from ..application.ports import Row
from ..domain import asset
from .tests import TEACHER

router = APIRouter(route_class=GuardedRoute)


@dataclass(frozen=True)
class FileUseCases:
    upload: UploadFile
    url: FileUrl
    retry_ocr: RetryOcr


def get_use_cases(request: Request) -> FileUseCases:
    use_cases: FileUseCases = request.app.state.files
    return use_cases


UseCases = Annotated[FileUseCases, Depends(get_use_cases)]


async def receive_body(request: Request, path: Path) -> int:
    """Streams the body to `path`, stopping at the limit even if Content-Length is missing or false."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > asset.MAX_BYTES:
        raise HttpError(413, "file_too_large")
    size = 0
    with path.open("wb") as out:
        async for chunk in request.stream():
            size += len(chunk)
            if size > asset.MAX_BYTES:
                raise HttpError(413, "file_too_large")
            await run_in_threadpool(out.write, chunk)
    return size


async def upload(
    request: Request,
    use: FileUseCases,
    identity: IdentityDep,
    test_id: UUID,
    kind: asset.AssetKind,
    process: bool = False,
    with_answers: bool = False,
) -> Row:
    await run_in_threadpool(use.upload.check, identity, test_id)
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if not asset.accepts(kind, media_type):
        raise HttpError(415, "not_pdf")
    handle, name = tempfile.mkstemp(suffix=".pdf")
    os.close(handle)
    path = Path(name)
    try:
        size = await receive_body(request, path)
        received = Upload(kind, path, media_type, size, process, with_answers)
        return await run_in_threadpool(use.upload, identity, test_id, received)
    finally:
        path.unlink(missing_ok=True)


@router.put("/api/tests/{id}/pdf")
@access(TEACHER)
async def put_pdf(
    id: UUID, request: Request, use: UseCases, identity: IdentityDep, process: bool = False
) -> Any:
    return await upload(request, use, identity, id, "student_pdf", process)


@router.put("/api/tests/{id}/key-source")
@access(TEACHER)
async def put_key_source(
    id: UUID, request: Request, use: UseCases, identity: IdentityDep, read: bool = False
) -> Any:
    """With `read`, a file the import would find no answers in is refused and changes nothing."""
    return await upload(request, use, identity, id, "key_source", with_answers=read)


@router.get("/api/tests/{id}/pdf-url")
@access(TEACHER)
def pdf_url(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return JSONResponse(use.url(identity, id, "student_pdf"), headers={"Cache-Control": "no-store"})


@router.get("/api/tests/{id}/key-source-url")
@access(TEACHER)
def key_source_url(id: UUID, use: UseCases, identity: IdentityDep, revision: UUID | None = None) -> Any:
    """With `revision`, a file replaced since the caller read its key is refused."""
    return JSONResponse(use.url(identity, id, "key_source", revision), headers={"Cache-Control": "no-store"})


@router.post("/api/tests/{id}/ocr")
@access(TEACHER)
def retry_ocr(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.retry_ocr(identity, id)
