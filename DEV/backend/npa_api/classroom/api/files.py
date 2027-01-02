"""Class Files API routes and streaming multipart upload reader (25 MB cap enforced while streaming)."""

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import unquote
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import Field

from ...shared.api.http import GuardedRoute, HttpError, IdentityDep, access
from ...shared.application.fields import CamelBody, NameField
from ...shared.domain.identity import Role
from ..application.files import (
    CreateFolder,
    DeleteClassFile,
    DeleteFolder,
    GetClassFileUrl,
    GetFilesTree,
    RenameFolder,
    UpdateClassQuota,
    UploadClassFile,
)
from ..domain.files import MAX_CLASS_QUOTA_BYTES, MAX_FILE_BYTES

router = APIRouter(route_class=GuardedRoute)
MEMBERS: tuple[Role, ...] = ("teacher", "student")
ADMIN: tuple[Role, ...] = ("admin",)

MULTIPART_OVERHEAD = 64 * 1024
_BOUNDARY_RE = re.compile(r'boundary=(?:"([^"]+)"|([^\s;]+))', re.IGNORECASE)
_PARAM_RE = re.compile(r';\s*([a-zA-Z0-9_*]+)=(?:"([^"]*)"|([^\s;]+))')


@dataclass(frozen=True)
class ClassFileUseCases:
    tree: GetFilesTree
    create_folder: CreateFolder
    rename_folder: RenameFolder
    delete_folder: DeleteFolder
    upload_file: UploadClassFile
    file_url: GetClassFileUrl
    delete_file: DeleteClassFile
    update_quota: UpdateClassQuota


def get_use_cases(request: Request) -> ClassFileUseCases:
    use_cases: ClassFileUseCases = request.app.state.class_files
    return use_cases


UseCases = Annotated[ClassFileUseCases, Depends(get_use_cases)]


Id = Annotated[UUID, Field(strict=False)]


class CreateFolderBody(CamelBody):
    name: NameField
    parent_id: Id | None = None


class RenameFolderBody(CamelBody):
    name: NameField


class UpdateQuotaBody(CamelBody):
    quota_bytes: int = Field(ge=1, le=MAX_CLASS_QUOTA_BYTES)


def _extract_boundary(content_type: str) -> bytes:
    if not content_type.lower().startswith("multipart/form-data"):
        raise HttpError(400, "invalid_input")
    match = _BOUNDARY_RE.search(content_type)
    if not match:
        raise HttpError(400, "invalid_input")
    token = match.group(1) or match.group(2)
    if not token:
        raise HttpError(400, "invalid_input")
    return token.encode("latin-1")


def _parse_disposition(header_block: bytes) -> tuple[str | None, str | None]:
    name: str | None = None
    filename: str | None = None
    filename_star: str | None = None
    for line in header_block.split(b"\r\n"):
        key, sep, val = line.partition(b":")
        if not sep or key.strip().lower() != b"content-disposition":
            continue
        decoded = val.decode("utf-8", errors="replace")
        for m in _PARAM_RE.finditer(decoded):
            p_name = m.group(1).lower()
            p_val = m.group(2) if m.group(2) is not None else m.group(3)
            if p_name == "name":
                name = p_val
            elif p_name == "filename":
                filename = p_val
            elif p_name == "filename*":
                _, _, encoded = p_val.partition("''")
                filename_star = unquote(encoded or p_val)
    return name, filename_star or filename


async def _stream_multipart_upload(request: Request, dest: Path) -> tuple[str | None, UUID | None]:
    """Streams a multipart/form-data request directly to `dest`, aborting immediately if > 25 MB."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_FILE_BYTES + MULTIPART_OVERHEAD:
        raise HttpError(413, "file_too_large")

    boundary = _extract_boundary(request.headers.get("content-type", ""))
    first_delim = b"--" + boundary
    next_delim = b"\r\n--" + boundary
    keep_tail = len(next_delim)

    total_read = 0
    file_size = 0
    got_file = False
    filename: str | None = None
    folder_id_raw: str | None = None

    state = "preamble"  # preamble | headers | file_body | field_body | done
    current_field: str | None = None
    field_buf = bytearray()
    buf = bytearray()

    with dest.open("wb") as out:
        async for chunk in request.stream():
            total_read += len(chunk)
            if total_read > MAX_FILE_BYTES + MULTIPART_OVERHEAD:
                raise HttpError(413, "file_too_large")
            buf += chunk

            while state != "done":
                if state == "preamble":
                    idx = buf.find(first_delim)
                    if idx == -1:
                        if len(buf) > len(first_delim):
                            del buf[: len(buf) - len(first_delim)]
                        break
                    after = idx + len(first_delim)
                    if len(buf) < after + 2:
                        break
                    tail = bytes(buf[after : after + 2])
                    if tail == b"--":
                        state = "done"
                        break
                    if tail != b"\r\n":
                        raise HttpError(400, "invalid_input")
                    del buf[: after + 2]
                    state = "headers"

                elif state == "headers":
                    end_hdr = buf.find(b"\r\n\r\n")
                    if end_hdr == -1:
                        if len(buf) > 16384:
                            raise HttpError(400, "invalid_input")
                        break
                    header_block = bytes(buf[:end_hdr])
                    del buf[: end_hdr + 4]
                    part_name, part_filename = _parse_disposition(header_block)
                    if part_name == "file":
                        if got_file:
                            raise HttpError(400, "invalid_input")
                        got_file = True
                        filename = part_filename
                        state = "file_body"
                    else:
                        current_field = part_name
                        field_buf.clear()
                        state = "field_body"

                elif state in ("file_body", "field_body"):
                    idx = buf.find(next_delim)
                    if idx != -1:
                        piece = bytes(buf[:idx])
                        after = idx + len(next_delim)
                        if len(buf) < after + 2:
                            break
                        tail = bytes(buf[after : after + 2])
                        if tail not in (b"\r\n", b"--"):
                            raise HttpError(400, "invalid_input")
                        if state == "file_body":
                            file_size += len(piece)
                            if file_size > MAX_FILE_BYTES:
                                raise HttpError(413, "file_too_large")
                            if piece:
                                await run_in_threadpool(out.write, piece)
                        else:
                            if len(field_buf) + len(piece) <= 256:
                                field_buf += piece
                            if current_field in ("folderId", "folder_id"):
                                folder_id_raw = field_buf.decode("utf-8", errors="replace").strip() or None
                        del buf[: after + 2]
                        state = "done" if tail == b"--" else "headers"
                    else:
                        safe_len = len(buf) - keep_tail
                        if safe_len <= 0:
                            break
                        piece = bytes(buf[:safe_len])
                        del buf[:safe_len]
                        if state == "file_body":
                            file_size += len(piece)
                            if file_size > MAX_FILE_BYTES:
                                raise HttpError(413, "file_too_large")
                            await run_in_threadpool(out.write, piece)
                        elif len(field_buf) + len(piece) <= 256:
                            field_buf += piece

    if not got_file or state != "done":
        raise HttpError(400, "invalid_input")

    folder_id: UUID | None = None
    if folder_id_raw:
        try:
            folder_id = UUID(folder_id_raw)
        except ValueError:
            raise HttpError(400, "invalid_input") from None

    return filename, folder_id


@router.get("/api/classes/{id}/files/tree")
@access(MEMBERS)
def get_files_tree(id: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return use.tree(identity, id)


@router.post("/api/classes/{id}/folders", status_code=201)
@access(MEMBERS)
def create_folder(id: UUID, body: CreateFolderBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.create_folder(identity, id, body.name, body.parent_id)


@router.patch("/api/classes/{id}/folders/{folderId}")
@access(MEMBERS)
def rename_folder(
    id: UUID, folderId: UUID, body: RenameFolderBody, use: UseCases, identity: IdentityDep
) -> Any:
    return use.rename_folder(identity, id, folderId, body.name)


@router.delete("/api/classes/{id}/folders/{folderId}", status_code=204)
@access(MEMBERS)
def delete_folder(id: UUID, folderId: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.delete_folder(identity, id, folderId)


@router.post("/api/classes/{id}/files", status_code=201)
@access(MEMBERS)
async def upload_class_file(
    id: UUID, request: Request, use: UseCases, identity: IdentityDep
) -> Any:
    await run_in_threadpool(use.upload_file.check, identity, id)
    handle, name = tempfile.mkstemp(prefix="class-file-")
    os.close(handle)
    path = Path(name)
    try:
        filename, folder_id = await _stream_multipart_upload(request, path)
        return await run_in_threadpool(use.upload_file, identity, id, path, filename, folder_id)
    finally:
        path.unlink(missing_ok=True)


@router.get("/api/classes/{id}/files/{fileId}/url")
@access(MEMBERS)
def get_class_file_url(id: UUID, fileId: UUID, use: UseCases, identity: IdentityDep) -> Any:
    return JSONResponse(use.file_url(identity, id, fileId), headers={"Cache-Control": "no-store"})


@router.delete("/api/classes/{id}/files/{fileId}", status_code=204)
@access(MEMBERS)
def delete_class_file(id: UUID, fileId: UUID, use: UseCases, identity: IdentityDep) -> None:
    use.delete_file(identity, id, fileId)


@router.patch("/api/admin/classes/{id}/quota")
@access(ADMIN)
def update_class_quota(
    id: UUID, body: UpdateQuotaBody, use: UseCases, identity: IdentityDep
) -> Any:
    return use.update_quota(identity, id, body.quota_bytes)
