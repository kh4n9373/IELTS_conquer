"""Upload, open and re-read the files of a test. Uploaded files are untrusted."""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from ...shared.application.files import FileStore
from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.asset import DOCX_TYPE, PDF_TYPE, AssetKind, require_size, starts_ocr
from ..domain.key_import import parse_key_lines
from .ports import Begin, InspectPdf, PdfInfo, ReadPdfLines, ReplaceWithPdf, Row
from .test_queries import load
from .tests import lock_draft, lock_test

log = logging.getLogger("npa.files")
URL_SECONDS = 300


@dataclass(frozen=True)
class Upload:
    kind: AssetKind
    path: Path  # a temp file, overwritten when it is an image; the caller deletes it
    media_type: str
    size: int
    process: bool
    with_answers: bool = False  # refuse a file whose text holds no answers, and keep the old one


def require_store(store: FileStore | None) -> FileStore:
    if store is None:
        raise DomainError("storage_unavailable")
    return store


def forget(store: FileStore, key: str, test_id: UUID, kind: AssetKind) -> None:
    try:
        store.delete(key)
    except Exception as err:
        # Only identifiers the API already exposes are logged; the key and endpoint are not.
        log.warning("Object cleanup failed for test %s (%s): %s", test_id, kind, type(err).__name__)


@dataclass(frozen=True)
class UploadFile:
    begin: Begin
    now: Clock
    store: FileStore | None  # None: no file storage is set up
    replace_with_pdf: ReplaceWithPdf
    inspect_pdf: InspectPdf
    inspect_docx: InspectPdf
    key_lines: ReadPdfLines

    def check(self, identity: Identity, test_id: UUID) -> None:
        """Before the body is read: a stranger or a finished test costs the server no upload."""
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
        require_store(self.store)

    def __call__(self, identity: Identity, test_id: UUID, upload: Upload) -> Row:
        """No transaction is open while the file is converted, read or stored."""
        store = require_store(self.store)
        size = upload.size
        is_docx = upload.media_type == DOCX_TYPE
        if upload.media_type != PDF_TYPE and not is_docx:
            self.replace_with_pdf(upload.path, upload.media_type)
            size = upload.path.stat().st_size
            require_size(size)
        info = (self.inspect_docx if is_docx else self.inspect_pdf)(upload.path)
        if upload.with_answers:
            if not info.has_text_layer:
                raise DomainError("key_no_text_layer")
            if not any(draft.answers for draft in parse_key_lines(self.key_lines(upload.path))):
                raise DomainError("key_no_answers")
        key = f"tests/{test_id}/{uuid4()}.{'docx' if is_docx else 'pdf'}"
        try:
            store.put(key, upload.path)
        except Exception:
            # The client's error text holds the storage key, so it must not reach the crash log.
            raise DomainError("storage_unavailable") from None
        try:
            old_key = self.commit(identity, test_id, upload, key, size, info)
        except BaseException:
            forget(store, key, test_id, upload.kind)
            raise
        if old_key is not None:
            forget(store, old_key, test_id, upload.kind)
        return {
            "kind": upload.kind,
            "pageCount": info.page_count,
            "hasTextLayer": info.has_text_layer,
            "byteSize": size,
        }

    def commit(
        self, identity: Identity, test_id: UUID, upload: Upload, key: str, size: int, info: PdfInfo
    ) -> str | None:
        """Swaps the file of this kind in one transaction. Returns the old storage key."""
        kind = upload.kind
        with self.begin(identity) as work:
            test = lock_draft(work.tests, test_id)
            old_key = work.assets.remove(test_id, kind)
            asset_id = work.assets.add(test_id, test.teacher_id, kind, key, size, info)
            after: dict[str, Any] = {"kind": kind, "size": size, "pageCount": info.page_count}
            if kind == "student_pdf":
                after["sha256"] = info.sha256
            else:
                work.keys.forget_source(test_id)
            if starts_ocr(kind, upload.process):
                work.assets.approve_ocr(asset_id, identity.user_id, self.now())
                work.ocr_jobs.add(asset_id, test.teacher_id)
                after["ocrApproved"] = True
            work.audit(action="test.asset_upload", entity="test", entity_id=test_id, after=after)
        return old_key


@dataclass(frozen=True)
class FileUrl:
    begin: Begin
    store: FileStore | None

    def __call__(
        self, identity: Identity, test_id: UUID, kind: AssetKind, revision: UUID | None = None
    ) -> Row:
        """The key file holds answers: its URL and storage key are never logged."""
        with self.begin(identity) as work:
            load(work.rows, test_id)
            store = require_store(self.store)
            asset = work.assets.find(test_id, kind)
        if asset is None:
            raise DomainError("not_found")
        asset.require_revision(revision)
        try:
            url = store.signed_url(asset.storage_key, URL_SECONDS)
        except Exception:
            raise DomainError("storage_unavailable") from None
        return {"url": url, "expiresIn": URL_SECONDS}


@dataclass(frozen=True)
class RetryOcr:
    begin: Begin

    def __call__(self, identity: Identity, test_id: UUID) -> Row:
        with self.begin(identity) as work:
            test = lock_test(work.tests, test_id)
            test.require_not_archived()
            asset = work.assets.find(test_id, "student_pdf")
            if asset is None:
                raise DomainError("not_found")
            asset.require_ocr_approved()
            job = work.ocr_jobs.lock_latest(asset.id)
            if job is None:
                raise DomainError("ocr_not_retryable")
            job.require_failed()
            # A new row, not a reset: a stale worker's fence on the old id can then never match.
            work.ocr_jobs.delete(job.id)
            work.ocr_jobs.add(asset.id, test.teacher_id)
            work.audit(action="test.ocr_retry", entity="test", entity_id=test_id)
        return {"state": "queued", "errorCode": None}
