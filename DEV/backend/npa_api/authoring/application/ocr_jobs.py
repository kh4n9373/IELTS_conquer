"""Reads one file in the background: page text and questions from a student PDF, answers from a key file.

Each paid reply is saved in a transaction of its own as soon as it is there, so no worker pays for it again.
No transaction is open during a download, a call or a wait: the worker has few connections."""

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from ...shared.application.files import FileStore
from ...shared.domain.clock import Clock
from ..domain.key_import import KeyLine, parse_key_lines
from ..domain.ocr import (
    OcrError,
    Rows,
    clean_pages,
    found_answers,
    is_locked,
    key_lines,
    takes_questions,
    text_layer_rows,
)
from .apply_drafts import apply_drafts
from .ocr_ports import BeginOcr, Claim, JobFile, OcrJobExpired, OcrProvider, OcrStatus, Parser
from .ports import PdfRejected, ReadPdfLines
from .structure import StructureBody
from .write_structure import write_structure

LEASE = timedelta(minutes=15)
POLL_SECONDS = 5
# Stops polling early enough to settle the job before the lease runs out.
LEASE_MARGIN = timedelta(seconds=60)
MAX_POLLS = int((LEASE - LEASE_MARGIN).total_seconds() // POLL_SECONDS)


@dataclass(frozen=True)
class RunOcrJob:
    """Raises `OcrError` when the attempt failed. Returns quietly when the job is done, failed for good, or
    no longer ours: raising inside a transaction would undo the mark that stops a paid retry."""

    begin: BeginOcr
    store: FileStore
    provider: OcrProvider
    parser: Parser | None  # None: only the page text is stored
    pdf_lines: ReadPdfLines
    now: Clock
    sleep: Callable[[float], None]

    def __call__(self, job: Claim, lease_end: datetime) -> None:
        with self.begin(job) as work:
            file = work.job.file()
            if file is not None and is_locked(file.kind, file.status):
                # Stops before the paid provider call.
                work.job.fail_locked(self.now())
                return
        if file is None:
            return
        page_count = file.page_count or 0
        if file.kind == "student_pdf" and self.parser is not None:
            rows = self._saved_rows(job, page_count)
            if rows is None and file.has_text_layer:
                rows = self._text_layer(file.storage_key, page_count)
            if rows is not None:
                self._parse_and_store(job, file.test_id, rows, self.parser)
                return
        status = self._scan(job, file, lease_end)
        if status is None:
            return
        try:
            pages = self.provider.pages(status)
            rows = clean_pages(pages, page_count)
            lines = key_lines(pages) if file.kind == "key_source" else []
        except OcrError as err:
            if err.code == "bad_result":
                self._save_provider_id(job, None)
            raise
        if file.kind == "key_source":
            self._store_answers(job, file.test_id, lines, self.now())
        elif self.parser is not None:
            self._parse_and_store(job, file.test_id, rows, self.parser)
        else:
            self._store_text(job, file.test_id, rows, self.now())

    def _save_provider_id(self, job: Claim, provider_id: str | None) -> bool:
        """Commits on its own, so a crash after submit never causes a second paid submission."""
        with self.begin(job) as work:
            return work.job.set_provider_id(provider_id)

    def _submit(self, job: Claim, key: str) -> str | None:
        """Returns the stored provider id, or None when this claim no longer owns the job."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "source.pdf"
            try:
                self.store.get(key, path)
            except Exception:
                raise OcrError("storage_error") from None
            provider_id = self.provider.submit(path)
        return provider_id if self._save_provider_id(job, provider_id) else None

    def _scan(self, job: Claim, file: JobFile, lease_end: datetime) -> OcrStatus | None:
        """Waits for the finished scan. None when this claim no longer owns the job."""
        provider_id = job.provider_job_id
        if provider_id is None:
            provider_id = self._submit(job, file.storage_key)
            if provider_id is None:
                return None
        resubmitted = False
        deadline = lease_end - LEASE_MARGIN
        for _ in range(MAX_POLLS + 1):
            try:
                status = self.provider.status(provider_id)
            except OcrJobExpired:
                if resubmitted:
                    raise
                resubmitted = True
                if not self._save_provider_id(job, None):
                    return None
                provider_id = self._submit(job, file.storage_key)
                if provider_id is None:
                    return None
                continue
            if status.state == "failed":
                self._save_provider_id(job, None)
                raise OcrError("provider_error")
            if status.state == "done":
                return status
            if self.now() + timedelta(seconds=POLL_SECONDS) > deadline:
                break
            self.sleep(POLL_SECONDS)
        raise OcrError("provider_timeout")

    def _saved_rows(self, job: Claim, page_count: int) -> Rows | None:
        """Text kept from an earlier attempt, so a retry after a failed parse does not pay for OCR again."""
        with self.begin(job) as work:
            rows = work.job.texts()
        return rows if rows and len(rows) == page_count else None

    def _text_layer(self, key: str, page_count: int) -> Rows:
        """A PDF with a text layer is read here and never sent to OCR."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "source.pdf"
            try:
                self.store.get(key, path)
                lines = self.pdf_lines(path)
            except PdfRejected:
                raise OcrError("bad_result") from None
            except Exception:
                raise OcrError("storage_error") from None
        return text_layer_rows(lines, page_count)

    def _parse_and_store(self, job: Claim, test_id: UUID, rows: Rows, parser: Parser) -> None:
        """The job stays running (the test shows as processing) until the questions are in."""
        with self.begin(job) as work:
            if not work.job.hold():
                return
            work.job.replace_texts(rows)
        self._store_text(job, test_id, rows, self.now(), parser(rows))

    def _store_text(
        self, job: Claim, test_id: UUID, rows: Rows, now: datetime, structure: StructureBody | None = None
    ) -> None:
        with self.begin(job) as work:
            # The same lock order as a file swap and `_store_answers`, so they cannot deadlock.
            status = work.job.lock_test(test_id)
            if status is None or not work.job.finish(now):
                return
            work.job.replace_texts(rows)
            takes = takes_questions(status, work.job.has_questions(test_id))
            if structure is not None and takes:
                write_structure(work.tests, work.keys, test_id, job.teacher_id, structure)

    def _store_answers(self, job: Claim, test_id: UUID, lines: list[KeyLine], now: datetime) -> None:
        """Answers go to the draft key only, never to the page texts, which later feed AI features."""
        drafts = parse_key_lines(lines)
        with self.begin(job) as work:
            status = work.job.lock_test(test_id)
            if status is None:
                return
            if is_locked("key_source", status):
                work.job.fail_locked(now)
                return
            if not work.job.finish(now):
                return
            counts, _ = apply_drafts(work.tests, work.keys, test_id, drafts, "scan")
            if not found_answers(counts):
                work.job.fail_no_answers()
