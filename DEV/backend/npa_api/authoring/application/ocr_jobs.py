"""Reads one file in the background: page text and questions from a student PDF, answers from a key file.

The page text is saved in a transaction of its own before the questions are asked for, so a try after a failed
answer does not read the file again. No transaction is open during a download, a reading or a call: the worker
has few connections."""

import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from ...shared.application.files import FileStore
from ...shared.domain.clock import Clock
from ..domain.key_import import KeyLine, parse_key_lines
from ..domain.ocr import (
    OcrError,
    OcrPage,
    Rows,
    clean_pages,
    found_answers,
    is_locked,
    key_lines,
    takes_questions,
    text_layer_rows,
)
from .apply_drafts import apply_drafts
from .ocr_ports import BeginOcr, Claim, OcrProvider, Parser
from .ports import PdfRejected, ReadPdfLines
from .structure import StructureBody
from .write_structure import write_structure

LEASE = timedelta(minutes=15)


@dataclass(frozen=True)
class RunOcrJob:
    """Raises `OcrError` when the attempt failed. Returns quietly when the job is done, failed for good, or
    no longer ours: raising inside a transaction would undo the mark that stops a retry."""

    begin: BeginOcr
    store: FileStore
    provider: OcrProvider | None  # None: only a file with a text layer can be read
    parser: Parser | None  # None: only the page text is stored
    pdf_lines: ReadPdfLines
    now: Clock

    def __call__(self, job: Claim) -> None:
        with self.begin(job) as work:
            file = work.job.file()
            if file is not None and is_locked(file.kind, file.status):
                # Stops before the file is read, which takes minutes.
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
        pages = self._scan(file.storage_key)
        rows = clean_pages(pages, page_count)
        if file.kind == "key_source":
            self._store_answers(job, file.test_id, key_lines(pages), self.now())
        elif self.parser is not None:
            self._parse_and_store(job, file.test_id, rows, self.parser)
        else:
            self._store_text(job, file.test_id, rows, self.now())

    def _scan(self, key: str) -> list[OcrPage]:
        if self.provider is None:  # the claim leaves these files alone
            raise OcrError("provider_error")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "source.pdf"
            try:
                self.store.get(key, path)
            except Exception:
                raise OcrError("storage_error") from None
            return self.provider.read(path)

    def _saved_rows(self, job: Claim, page_count: int) -> Rows | None:
        """Text kept from an earlier attempt, so a retry after a failed parse does not read the file again."""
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
            counts = apply_drafts(work.tests, work.keys, test_id, drafts, "scan").counts
            if not found_answers(counts):
                work.job.fail_no_answers()
