"""Read, type, review, import and scan the draft answer key (Bảng đáp án) of a test.
Admins can read the audit log, so it gets question numbers and counts, never an answer."""

import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from ...shared.application.files import FileStore
from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.answer_key import Correction, overlong, require_as_seen, require_questions
from ..domain.asset import Asset
from ..domain.key_import import KeyLine, parse_key_lines
from .apply_drafts import apply_drafts
from .files import require_store
from .ports import AssetStore, Begin, OcrQueue, ReadPdfLines, Row, Work
from .structure import SaveNumber
from .tests import lock_draft


def load_key(work: Work, test_id: UUID) -> Row:
    key = work.keys.latest_version(test_id)
    if key is None:
        return {"version": None, "approvedAt": None, "items": []}
    return {"version": key.version, "approvedAt": key.approved_at, "items": work.key_rows.items(key.id)}


def key_source(assets: AssetStore, test_id: UUID) -> Asset:
    asset = assets.find(test_id, "key_source")
    if asset is None:
        raise DomainError("key_source_missing")
    return asset


def require_no_scan(ocr_jobs: OcrQueue, test_id: UUID) -> None:
    if ocr_jobs.scanning_key(test_id):
        raise DomainError("ocr_in_progress")


@dataclass(frozen=True)
class KeyQueries:
    begin: Begin

    def one(self, identity: Identity, test_id: UUID) -> Row:
        with self.begin(identity) as work:
            if not work.key_rows.hold(test_id):
                raise DomainError("not_found")
            return {
                **load_key(work, test_id),
                "keyRevision": work.key_rows.revision(test_id),
                "scan": work.key_rows.scan(test_id),
                "source": work.key_rows.source(test_id),
            }


@dataclass(frozen=True)
class TypeAnswers:
    begin: Begin

    def __call__(
        self,
        identity: Identity,
        test_id: UUID,
        answers: Mapping[int, list[str]],
        save: SaveNumber | None = None,
    ) -> Row:
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            shapes = work.tests.shapes(test_id)
            require_questions(answers, shapes)
            key = work.keys.latest_version(test_id, create=True)
            assert key is not None  # noqa: S101
            page, at = (None, None) if save is None else (save.page, save.number)
            correction = Correction(work.tests.next_key_revision(test_id), page, at)
            work.keys.upsert(key.id, answers, "manual", correction)
            for number in answers:
                if overlong(shapes[number], answers[number]):
                    work.keys.flag(key.id, number)
            after = {"questions": sorted(answers), "count": len(answers)}
            work.audit(action="key.update", entity="test", entity_id=test_id, after=after)
            return load_key(work, test_id)


@dataclass(frozen=True)
class ReviewAnswers:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, test_id: UUID, seen: Mapping[int, list[str]]) -> Row:
        """Each number comes with the answers the teacher saw."""
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            key = work.keys.latest_version(test_id)
            if key is None:
                raise DomainError("invalid_input")
            require_no_scan(work.ocr_jobs, test_id)
            require_as_seen(work.keys.answers(key.id), seen)
            work.keys.review(key.id, seen, identity.user_id, self.now())
            after = {"questions": sorted(seen), "count": len(seen)}
            work.audit(action="key.review", entity="test", entity_id=test_id, after=after)
            return load_key(work, test_id)


def read_key_lines(store: FileStore | None, pdf_lines: ReadPdfLines, storage_key: str) -> list[KeyLine]:
    store = require_store(store)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "key.pdf"
        try:
            store.get(storage_key, path)
        except Exception:
            # The client's error text holds the storage key, so it must not reach the crash log.
            raise DomainError("storage_unavailable") from None
        return pdf_lines(path)


@dataclass(frozen=True)
class ImportKey:
    begin: Begin
    store: FileStore | None  # None: no file storage is set up
    pdf_lines: ReadPdfLines

    def __call__(self, identity: Identity, test_id: UUID) -> Row:
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            asset = key_source(work.assets, test_id)
            asset.require_text_layer()
        # The file is read outside the transaction so a slow download never holds the test lock.
        drafts = parse_key_lines(read_key_lines(self.store, self.pdf_lines, asset.storage_key))
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            key_source(work.assets, test_id).require_revision(asset.id)
            counts, conflicts = apply_drafts(work.tests, work.keys, test_id, drafts, "text_layer")
            work.audit(action="key.import", entity="test", entity_id=test_id, after=counts)
        return {**counts, "conflicts": conflicts}


@dataclass(frozen=True)
class ScanKey:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, test_id: UUID) -> Row:
        """This click is the recorded permission to read this exact stored file with OCR."""
        with self.begin(identity) as work:
            test = lock_draft(work.tests, test_id)
            asset = key_source(work.assets, test_id)
            asset.require_no_text_layer()
            require_no_scan(work.ocr_jobs, test_id)
            # A new row, not a reset: a stale worker's fence on the old id can then never match.
            work.ocr_jobs.delete_all(asset.id)
            work.assets.approve_ocr(asset.id, identity.user_id, self.now())
            work.ocr_jobs.add(asset.id, test.teacher_id)
            work.audit(action="key.scan", entity="test", entity_id=test_id, after={"ocrApproved": True})
        return {"state": "queued", "errorCode": None}
