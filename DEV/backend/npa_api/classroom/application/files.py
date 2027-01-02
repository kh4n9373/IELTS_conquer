"""Class Files use cases: tree, folders (depth 1-3), safe upload, presigned GET, delete, admin quota."""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID, uuid4

from ...delivery.domain.attempt import grace_cutoff
from ...shared.application.audit import Audit
from ...shared.application.files import FileStore
from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.files import (
    MAX_CLASS_QUOTA_BYTES,
    MAX_FOLDER_DEPTH,
    detect_file_type,
    presign_disposition,
    presign_ttl,
    sanitize_filename,
)

log = logging.getLogger("npa.class_files")
Row = dict[str, Any]


class ClassFilesRepo(Protocol):
    def has_active_exam_attempt(self, cutoff: datetime) -> bool: ...
    def find_class_access(self, class_id: UUID) -> Row | None: ...
    def used_bytes(self, class_id: UUID) -> int: ...
    def list_folders(self, class_id: UUID) -> list[Row]: ...
    def list_files(self, class_id: UUID) -> list[Row]: ...
    def find_folder(self, class_id: UUID, folder_id: UUID) -> Row | None: ...
    def create_folder(
        self, class_id: UUID, parent_id: UUID | None, name: str, depth: int, created_by: UUID
    ) -> Row: ...
    def rename_folder(self, class_id: UUID, folder_id: UUID, name: str) -> Row | None: ...
    def folder_subtree_storage_keys(self, class_id: UUID, folder_id: UUID) -> list[str]: ...
    def delete_folder(self, class_id: UUID, folder_id: UUID) -> bool: ...
    def lock_class_for_quota(self, class_id: UUID) -> int | None: ...
    def create_file(
        self,
        *,
        file_id: UUID,
        class_id: UUID,
        folder_id: UUID | None,
        uploader_id: UUID,
        filename: str,
        mime_type: str,
        size_bytes: int,
        storage_key: str,
    ) -> Row: ...
    def find_file(self, class_id: UUID, file_id: UUID) -> Row | None: ...
    def delete_file(self, class_id: UUID, file_id: UUID) -> str | None: ...
    def update_class_quota(self, class_id: UUID, quota_bytes: int) -> Row | None: ...


@dataclass(frozen=True)
class ClassFilesWork:
    files: ClassFilesRepo
    audit: Audit


BeginClassFiles = Callable[[Identity], AbstractContextManager[ClassFilesWork]]


def _require_no_active_exam(identity: Identity, work: ClassFilesWork, now: datetime) -> None:
    if identity.role == "student" and work.files.has_active_exam_attempt(grace_cutoff(now)):
        raise DomainError("exam_locked")


def _require_class_read(identity: Identity, work: ClassFilesWork, class_id: UUID, now: datetime) -> Row:
    _require_no_active_exam(identity, work, now)
    cls = work.files.find_class_access(class_id)
    if cls is None:
        raise DomainError("not_found")
    return cls


def _require_class_manage(identity: Identity, work: ClassFilesWork, class_id: UUID, now: datetime) -> Row:
    cls = _require_class_read(identity, work, class_id, now)
    if not cls["canManage"]:
        raise DomainError("forbidden")
    if cls["status"] != "active":
        raise DomainError("class_archived")
    return cls


def _cleanup_storage_keys(store: FileStore | None, keys: list[str]) -> None:
    if store is None:
        return
    for key in keys:
        try:
            store.delete_object(key)
        except Exception:
            log.warning("Failed to delete class file object from storage: %s", key, exc_info=True)


@dataclass(frozen=True)
class GetFilesTree:
    begin: BeginClassFiles
    now: Clock

    def __call__(self, identity: Identity, class_id: UUID) -> Row:
        with self.begin(identity) as work:
            cls = _require_class_read(identity, work, class_id, self.now())
            return {
                "usedBytes": work.files.used_bytes(class_id),
                "quotaBytes": int(cls["quotaBytes"]),
                "folders": work.files.list_folders(class_id),
                "files": work.files.list_files(class_id),
            }


@dataclass(frozen=True)
class CreateFolder:
    begin: BeginClassFiles
    now: Clock

    def __call__(
        self, identity: Identity, class_id: UUID, name: str, parent_id: UUID | None = None
    ) -> Row:
        with self.begin(identity) as work:
            _require_class_manage(identity, work, class_id, self.now())
            depth = 1
            if parent_id is not None:
                parent = work.files.find_folder(class_id, parent_id)
                if parent is None:
                    raise DomainError("not_found")
                if parent["isSystem"]:
                    raise DomainError("system_folder_readonly")
                depth = int(parent["depth"]) + 1
                if depth > MAX_FOLDER_DEPTH:
                    raise DomainError("folder_depth_exceeded")
            folder = work.files.create_folder(class_id, parent_id, name, depth, identity.user_id)
            work.audit(
                action="class.folder_create",
                entity="class_folder",
                entity_id=folder["id"],
                after={"classId": str(class_id), "name": name, "depth": depth},
            )
            return folder


@dataclass(frozen=True)
class RenameFolder:
    begin: BeginClassFiles
    now: Clock

    def __call__(self, identity: Identity, class_id: UUID, folder_id: UUID, name: str) -> Row:
        with self.begin(identity) as work:
            _require_class_manage(identity, work, class_id, self.now())
            before = work.files.find_folder(class_id, folder_id)
            if before is None:
                raise DomainError("not_found")
            if before["isSystem"]:
                raise DomainError("system_folder_readonly")
            updated = work.files.rename_folder(class_id, folder_id, name)
            if updated is None:
                raise DomainError("not_found")
            work.audit(
                action="class.folder_rename",
                entity="class_folder",
                entity_id=folder_id,
                before={"name": before["name"]},
                after={"name": name},
            )
            return updated


@dataclass(frozen=True)
class DeleteFolder:
    begin: BeginClassFiles
    now: Clock
    store: FileStore | None

    def __call__(self, identity: Identity, class_id: UUID, folder_id: UUID) -> None:
        keys: list[str] = []
        with self.begin(identity) as work:
            _require_class_manage(identity, work, class_id, self.now())
            folder = work.files.find_folder(class_id, folder_id)
            if folder is None:
                raise DomainError("not_found")
            if folder["isSystem"]:
                raise DomainError("system_folder_readonly")
            keys = work.files.folder_subtree_storage_keys(class_id, folder_id)
            if not work.files.delete_folder(class_id, folder_id):
                raise DomainError("not_found")
            work.audit(
                action="class.folder_delete",
                entity="class_folder",
                entity_id=folder_id,
                after={"classId": str(class_id), "deletedFiles": len(keys)},
            )
        _cleanup_storage_keys(self.store, keys)


@dataclass(frozen=True)
class UploadClassFile:
    begin: BeginClassFiles
    now: Clock
    store: FileStore | None

    def check(self, identity: Identity, class_id: UUID) -> None:
        if self.store is None:
            raise DomainError("storage_unavailable")
        with self.begin(identity) as work:
            _require_class_manage(identity, work, class_id, self.now())

    def __call__(
        self,
        identity: Identity,
        class_id: UUID,
        temp_path: Path,
        raw_filename: str | None,
        folder_id: UUID | None = None,
    ) -> Row:
        if self.store is None:
            raise DomainError("storage_unavailable")
        mime_type, ext = detect_file_type(temp_path)
        size_bytes = temp_path.stat().st_size
        filename = sanitize_filename(raw_filename, ext)
        file_id = uuid4()
        storage_key = f"classes/{class_id}/{file_id}{ext}"

        uploaded = False
        try:
            with self.begin(identity) as work:
                _require_class_manage(identity, work, class_id, self.now())
                quota_bytes = work.files.lock_class_for_quota(class_id)
                if quota_bytes is None:
                    raise DomainError("forbidden")
                if folder_id is not None:
                    folder = work.files.find_folder(class_id, folder_id)
                    if folder is None:
                        raise DomainError("not_found")
                    if folder["isSystem"]:
                        raise DomainError("system_folder_readonly")
                used = work.files.used_bytes(class_id)
                if used + size_bytes > quota_bytes:
                    raise DomainError("class_quota_exceeded")

                self.store.put(storage_key, temp_path)
                uploaded = True
                created = work.files.create_file(
                    file_id=file_id,
                    class_id=class_id,
                    folder_id=folder_id,
                    uploader_id=identity.user_id,
                    filename=filename,
                    mime_type=mime_type,
                    size_bytes=size_bytes,
                    storage_key=storage_key,
                )
                work.audit(
                    action="class.file_upload",
                    entity="class_file",
                    entity_id=file_id,
                    after={
                        "classId": str(class_id),
                        "folderId": str(folder_id) if folder_id else None,
                        "mimeType": mime_type,
                        "sizeBytes": size_bytes,
                    },
                )
                return {**created, "usedBytes": used + size_bytes, "quotaBytes": quota_bytes}
        except Exception:
            if uploaded:
                _cleanup_storage_keys(self.store, [storage_key])
            raise


@dataclass(frozen=True)
class GetClassFileUrl:
    begin: BeginClassFiles
    now: Clock
    store: FileStore | None

    def __call__(self, identity: Identity, class_id: UUID, file_id: UUID) -> Row:
        if self.store is None:
            raise DomainError("storage_unavailable")
        with self.begin(identity) as work:
            _require_class_read(identity, work, class_id, self.now())
            record = work.files.find_file(class_id, file_id)
            if record is None:
                raise DomainError("not_found")
            ttl = presign_ttl(str(record["mimeType"]))
            disposition = presign_disposition(str(record["mimeType"]), str(record["filename"]))
            url = self.store.presign_get(str(record["storageKey"]), ttl, disposition)
            return {"url": url, "expiresInSeconds": ttl}


@dataclass(frozen=True)
class DeleteClassFile:
    begin: BeginClassFiles
    now: Clock
    store: FileStore | None

    def __call__(self, identity: Identity, class_id: UUID, file_id: UUID) -> None:
        storage_key: str | None = None
        with self.begin(identity) as work:
            _require_class_manage(identity, work, class_id, self.now())
            record = work.files.find_file(class_id, file_id)
            if record is None:
                raise DomainError("not_found")
            if record["source"] == "chat":
                raise DomainError("system_folder_readonly")
            storage_key = work.files.delete_file(class_id, file_id)
            if storage_key is None:
                raise DomainError("not_found")
            work.audit(
                action="class.file_delete",
                entity="class_file",
                entity_id=file_id,
                after={"classId": str(class_id), "sizeBytes": int(record["sizeBytes"])},
            )
        if storage_key:
            _cleanup_storage_keys(self.store, [storage_key])


@dataclass(frozen=True)
class UpdateClassQuota:
    begin: BeginClassFiles

    def __call__(self, identity: Identity, class_id: UUID, quota_bytes: int) -> Row:
        if quota_bytes < 1 or quota_bytes > MAX_CLASS_QUOTA_BYTES:
            raise DomainError("invalid_input")
        with self.begin(identity) as work:
            updated = work.files.update_class_quota(class_id, quota_bytes)
            if updated is None:
                raise DomainError("not_found")
            work.audit(
                action="class.update_quota",
                entity="class",
                entity_id=class_id,
                after={"quotaBytes": quota_bytes},
            )
            return updated
