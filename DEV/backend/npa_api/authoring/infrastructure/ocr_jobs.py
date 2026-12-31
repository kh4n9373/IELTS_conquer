"""OCR jobs as the worker sees them, in PostgreSQL. The attempt that claimed the job fences every write."""

from datetime import datetime
from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ocr_ports import Claim, JobFile
from ..domain.ocr import ErrorCode, Rows
from ..domain.test import Status


def claim_job(conn: Conn, now: datetime, lease_until: datetime, *, scans: bool) -> Claim | None:
    """Without `scans` only a test file with a text layer is taken. The role of the worker on the Mac may only
    call the form with two arguments."""
    row = conn.execute(
        "select id, asset_id, teacher_id, attempts from app.ocr_claim(%s, %s)"
        if scans
        else "select id, asset_id, teacher_id, attempts from app.ocr_claim(%s, %s, false)",
        (now, lease_until),
    ).fetchone()
    return Claim(**row) if row else None


def settle_job(
    conn: Conn, job: Claim, state: str, code: ErrorCode, retry_at: datetime | None, now: datetime
) -> None:
    conn.execute(
        "select app.ocr_finish(%s, %s, %s, %s, %s, %s)", (job.id, job.attempts, state, code, retry_at, now)
    )


class PostgresClaimedJob:
    def __init__(self, tx: Conn, job: Claim) -> None:
        self.tx = tx
        self.job = job

    def file(self) -> JobFile | None:
        row = self.tx.execute(
            """select a.storage_key, a.page_count, a.kind, a.test_id, a.has_text_layer, t.status
               from test_assets a join tests t on t.id = a.test_id where a.id = %s""",
            (self.job.asset_id,),
        ).fetchone()
        return JobFile(**row) if row else None

    def hold(self) -> bool:
        owned = self.tx.execute(
            "select 1 from ocr_jobs where id = %s and state = 'running' and attempts = %s for update",
            (self.job.id, self.job.attempts),
        ).fetchone()
        return owned is not None

    def lock_test(self, test_id: UUID) -> Status | None:
        row = self.tx.execute("select status from tests where id = %s for update", (test_id,)).fetchone()
        return row["status"] if row else None

    def finish(self, now: datetime) -> bool:
        updated = self.tx.execute(
            """update ocr_jobs set state = 'done', finished_at = %s, error_code = null, lease_until = null
               where id = %s and state = 'running' and attempts = %s""",
            (now, self.job.id, self.job.attempts),
        ).rowcount
        return updated == 1

    def fail_locked(self, now: datetime) -> None:
        self.tx.execute(
            """update ocr_jobs set state = 'failed', error_code = 'test_locked', finished_at = %s,
                 lease_until = null
               where id = %s and state = 'running' and attempts = %s""",
            (now, self.job.id, self.job.attempts),
        )

    def fail_no_answers(self) -> None:
        self.tx.execute(
            "update ocr_jobs set state = 'failed', error_code = 'no_answers_found' where id = %s",
            (self.job.id,),
        )

    def texts(self) -> Rows:
        found = self.tx.execute(
            "select page, text from page_texts where asset_id = %s order by page", (self.job.asset_id,)
        )
        return [(r["page"], r["text"]) for r in found]

    def replace_texts(self, rows: Rows) -> None:
        self.tx.execute("delete from page_texts where asset_id = %s", (self.job.asset_id,))
        with self.tx.cursor() as cursor:
            cursor.executemany(
                "insert into page_texts (asset_id, teacher_id, page, text) values (%s, %s, %s, %s)",
                [(self.job.asset_id, self.job.teacher_id, page, text) for page, text in rows],
            )

    def has_questions(self, test_id: UUID) -> bool:
        found = self.tx.execute("select 1 from questions where test_id = %s limit 1", (test_id,)).fetchone()
        return found is not None
