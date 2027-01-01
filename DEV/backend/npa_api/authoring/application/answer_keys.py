"""Read, type, review, import and scan the draft answer key (Bảng đáp án) of a test.
Admins can read the audit log, so it gets question numbers and counts, never an answer."""

import tempfile
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from ...shared.application.files import FileStore
from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.answer_key import NO_PAGE, Correction, all_from, overlong, require_as_seen, require_questions
from ..domain.asset import Asset
from ..domain.key_import import KeyLine, parse_key_lines
from .apply_drafts import apply_drafts
from .files import require_store
from .ports import AssetStore, Begin, OcrQueue, ReadPdfLines, Row, TestStore, Work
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


def by_question(
    tests: TestStore, test_id: UUID, sent: Mapping[int, list[str]], ids: Mapping[int, UUID]
) -> dict[int, list[str]]:
    """The answers by the number each question has now. `ids` says which question the page meant by a number.
    A page too old to say may mean another one once a question was deleted or moved."""
    if sent.keys() - ids.keys() and tests.renumbered(test_id):
        raise DomainError("key_changed")  # the only fitting message those pages have
    now = tests.question_ids(test_id) if ids else {}
    if not set(ids.values()) <= now.keys():
        raise DomainError("question_gone")
    found = {now[ids[n]] if n in ids else n: answers for n, answers in sent.items()}
    if len(found) != len(sent):
        raise DomainError("invalid_input")
    return found


def decide(
    tests: TestStore, test_id: UUID, numbers: Collection[int], save: SaveNumber, refused: bool = False
) -> set[int]:
    """Records that this page decided on these questions. Returns the ones it decided on again since."""
    ids = {number: i for i, number in tests.question_ids(test_id).items()}
    before = tests.decisions(test_id, save.page, refused)
    later = {n for n in numbers if before.get(ids[n], -1) >= save.number}
    if new := {ids[n]: save.number for n in numbers if n not in later}:
        tests.record_decisions(test_id, save.page, new, refused)
    return later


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
        ids: Mapping[int, UUID] | None = None,
    ) -> Row:
        """Without `ids` the teacher gave the numbers, in a pasted list. An answer older than what the same
        page decided since is not written."""
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            if ids is not None:
                answers = by_question(work.tests, test_id, answers, ids)
            shapes = work.tests.shapes(test_id)
            require_questions(answers, shapes)
            key = work.keys.latest_version(test_id, create=True)
            assert key is not None  # noqa: S101
            page, at = (None, None) if save is None else (save.page, save.number)
            if save is not None:
                later = decide(work.tests, test_id, answers, save)
                stored = work.keys.answers(key.id)
                later |= {n for n, s in stored.items() if s.typed_at(save.page) >= save.number}
                answers = {n: a for n, a in answers.items() if n not in later}
                if not answers:
                    return load_key(work, test_id)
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

    def __call__(
        self,
        identity: Identity,
        test_id: UUID,
        seen: Mapping[int, list[str]],
        ids: Mapping[int, UUID],
        save: SaveNumber | None = None,
        all_at: SaveNumber | None = None,
    ) -> Row:
        """Each number comes with the answers the teacher saw. With `save` the teacher approved this very
        answer, so one the same page sent earlier is not wanted any more: it never replaces the approved one,
        and loses its review if it got here first. `all_at`: when the page approved all of them at once."""
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            seen = by_question(work.tests, test_id, seen, ids)
            key = work.keys.latest_version(test_id)
            if key is None:
                raise DomainError("invalid_input")
            require_no_scan(work.ocr_jobs, test_id)
            stored = work.keys.answers(key.id)
            try:
                require_as_seen(stored, seen)
            except DomainError as refused:
                if save is None or refused.code != "key_changed":
                    raise
                # That the teacher wanted another answer stays on record, so this transaction is not undone.
                decide(work.tests, test_id, seen, save, refused=True)
                # An answer of this page from before that is not approved either. After an "approve all"
                # elsewhere the row does not say whose it is, but the page's own record does.
                ids = {number: i for i, number in work.tests.question_ids(test_id).items()}
                mine = work.tests.decisions(test_id, save.page)
                unwanted = []
                for n in (n for n, answers in seen.items() if stored[n].answers != answers):
                    c, at = stored[n].correction, stored[n].typed_at(save.page)
                    if c is not None and c.page is not None and c.page < 0:
                        at = max(mine.get(ids[n], -1), stored[n].typed_at(all_from(save.page)))
                    if 0 <= at < save.number:
                        unwanted.append(n)
                if work.keys.clear_reviews(key.id, unwanted):
                    after = {"questions": sorted(unwanted), "reviewsCleared": len(unwanted)}
                    work.audit(action="key.review", entity="test", entity_id=test_id, after=after)
            else:
                if save is not None:
                    decide(work.tests, test_id, seen, save)
                page, number = NO_PAGE, 0
                if at_once := save or all_at:
                    page = at_once.page if save else all_from(at_once.page)
                    number = at_once.number
                # The approval takes the place of the mark of an import. A page that had not seen that import
                # still must not replace it.
                imported = {
                    n: c.revision
                    for n in seen
                    if stored[n].origin != "manual" and (c := stored[n].correction) and c.page is None
                }
                if imported:
                    ids = {n: i for i, n in work.tests.question_ids(test_id).items()}
                    of_question = {ids[n]: revision for n, revision in imported.items()}
                    work.tests.record_decisions(test_id, NO_PAGE, of_question)
                approval = Correction(work.tests.next_key_revision(test_id), page, number)
                work.keys.review(key.id, seen, identity.user_id, self.now())
                work.keys.mark_approved(key.id, seen, approval)
                after = {"questions": sorted(seen), "count": len(seen)}
                work.audit(action="key.review", entity="test", entity_id=test_id, after=after)
                return load_key(work, test_id)
        raise DomainError("key_changed")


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

    def __call__(self, identity: Identity, test_id: UUID, keep: Collection[UUID] = ()) -> Row:
        """`keep`: questions with a typed answer that may still be on its way here."""
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            asset = key_source(work.assets, test_id)
            asset.require_text_layer()
        # The file is read outside the transaction so a slow download never holds the test lock.
        drafts = parse_key_lines(read_key_lines(self.store, self.pdf_lines, asset.storage_key))
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            key_source(work.assets, test_id).require_revision(asset.id)
            typed = {n for i, n in work.tests.question_ids(test_id).items() if i in keep}
            done = apply_drafts(work.tests, work.keys, test_id, drafts, "text_layer", typed)
            work.audit(action="key.import", entity="test", entity_id=test_id, after=done.counts)
        return {
            **done.counts,
            "conflicts": done.conflicts,
            "notes": done.notes,
            "unmatchedNumbers": done.unmatched,
        }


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
