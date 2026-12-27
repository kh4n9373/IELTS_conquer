"""Explanation jobs as the worker sees them, in SQL. The attempt that claimed a job fences its result."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from ...authoring.infrastructure.answer_keys import approved_version
from ...shared.infrastructure.db import Conn
from ..application.ports import Claim
from ..domain.explanations import Explanation, Item, Stored, content_hash
from .explanation_jobs import queue_explanations

# SQL for the text of section `s`: the typed body, else the OCR text of its passage pages.
PASSAGE = """coalesce(nullif(s.body, ''), (
    select string_agg(p.text, E'\\n' order by p.page) from page_texts p
    join test_assets a on a.id = p.asset_id and a.kind = 'student_pdf'
    where a.test_id = s.test_id and p.page = any(s.passage_pages)), '')"""


def claim_job(conn: Conn, now: datetime, lease_until: datetime) -> Claim | None:
    row = conn.execute("select * from app.explain_claim(%s, %s)", (now, lease_until)).fetchone()
    return Claim(**row) if row else None


def give_back_job(
    conn: Conn, job: Claim, state: str, code: str, retry_at: datetime | None, now: datetime
) -> None:
    conn.execute(
        "select app.explain_finish(%s, %s, %s, %s, %s, %s)",
        (job.id, job.attempts, state, code, retry_at, now),
    )


def read_items(tx: Conn, test_id: UUID) -> list[Item]:
    """The questions of a test that can be explained: those with text and an approved answer, in order."""
    found = tx.execute(
        f"""select q.id, q.number, q.question_type, q.prompt, q.options,
                  {PASSAGE} as passage,
                  coalesce((select i.answers from keys.answer_key_items i
                            where i.question_number = q.number
                              and i.version_id = {approved_version("q.test_id")}),
                           '{{}}') as accepted
           from questions q join sections s on s.id = q.section_id
           where q.test_id = %s and btrim(q.prompt) <> ''
           order by q.number""",  # noqa: S608  # a constant, no input
        (test_id,),
    ).fetchall()
    return [
        Item(
            r["id"],
            r["number"],
            r["question_type"],
            r["prompt"],
            list(r["options"]),
            list(r["accepted"]),
            r["passage"],
        )
        for r in found
        if r["accepted"]
    ]


def read_stored(tx: Conn, question_ids: list[UUID]) -> dict[UUID, Stored]:
    found = tx.execute(
        "select question_id, content_hash, source from keys.question_explanations"
        " where question_id = any(%s)",
        (question_ids,),
    )
    return {r["question_id"]: Stored(r["content_hash"], r["source"]) for r in found}


def lock_test(tx: Conn, test_id: UUID) -> dict[str, Any] | None:
    """The test, with the id of each question by number. A job cannot save its texts until `tx` ends."""
    test = tx.execute(
        "select title, status, teacher_id from tests where id = %s for update", (test_id,)
    ).fetchone()
    if test is None:
        return None
    found = tx.execute("select number, id from questions where test_id = %s", (test_id,))
    return {**test, "questions": {r["number"]: r["id"] for r in found}}


def delete_ai_explanations(tx: Conn, question_ids: list[UUID]) -> None:
    """Students stop seeing them at once. The next job writes them again."""
    tx.execute(
        "delete from keys.question_explanations where question_id = any(%s) and source = 'ai'",
        (question_ids,),
    )


class PostgresClaimedJob:
    def __init__(self, tx: Conn, job: Claim) -> None:
        self.tx = tx
        self.job = job

    def questions(self) -> list[Item]:
        return read_items(self.tx, self.job.test_id)

    def stored(self, items: list[Item]) -> dict[UUID, Stored]:
        return read_stored(self.tx, [i.question_id for i in items])

    def hold_key(self) -> None:
        self.tx.execute("select 1 from tests where id = %s for share", (self.job.test_id,))

    def finish(self, state: str, code: str | None, retry_at: datetime | None, now: datetime) -> bool:
        ended = None if state == "queued" else now
        updated = self.tx.execute(
            """update explain_jobs set state = %s, error_code = %s, lease_until = %s, finished_at = %s
               where id = %s and state = 'running' and attempts = %s""",
            (state, code, retry_at, ended, self.job.id, self.job.attempts),
        ).rowcount
        return updated == 1

    def save(self, written: list[tuple[Item, Explanation]]) -> None:
        with self.tx.cursor() as cursor:
            cursor.executemany(
                """insert into keys.question_explanations
                     (question_id, test_id, teacher_id, content_hash, accepted, correct, options, source)
                   values (%s, %s, %s, %s, %s, %s, %s, 'ai')
                   on conflict (question_id) do update
                     set content_hash = excluded.content_hash, accepted = excluded.accepted,
                         correct = excluded.correct, options = excluded.options, created_at = now()
                     where keys.question_explanations.source = 'ai'""",
                [
                    (
                        item.question_id,
                        self.job.test_id,
                        self.job.teacher_id,
                        content_hash(item),
                        item.accepted,
                        text.correct,
                        json.dumps(text.options, ensure_ascii=False),
                    )
                    for item, text in written
                ],
            )

    def queue_next(self) -> None:
        queue_explanations(self.tx, self.job.teacher_id, self.job.test_id)
