"""Rows for the answer key screen (Bảng đáp án), named as in the response."""

from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ports import Row
from .answer_keys import approved_version
from .test_rows import VISIBLE_JOB


class PostgresKeyRows:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def hold(self, test_id: UUID) -> bool:
        found = self.tx.execute("select 1 from tests where id = %s for share", (test_id,)).fetchone()
        return found is not None

    def revision(self, test_id: UUID) -> int:
        [row] = self.tx.execute("select key_revision from tests where id = %s", (test_id,)).fetchall()
        revision: int = row["key_revision"]
        return revision

    def items(self, version_id: UUID) -> list[Row]:
        return self.tx.execute(
            """select i.question_number as number, q.id as "questionId",
                      i.answers, i.origin, i.flagged, i.note,
                      i.reviewed_at is not null as reviewed, i.reviewed_at as "reviewedAt",
                      i.source_page as "sourcePage", i.source_bbox as "sourceBbox"
               from keys.answer_key_items i
               join keys.answer_key_versions v on v.id = i.version_id
               left join questions q on q.test_id = v.test_id and q.number = i.question_number
               where i.version_id = %s order by i.question_number""",
            (version_id,),
        ).fetchall()

    def history_head(self, test_id: UUID) -> Row:
        [head] = self.tx.execute(
            f"""select (select version from keys.answer_key_versions
                       where id = {approved_version("%(t)s")}) as version,
                      (select count(*) from attempts a join assignments g on g.id = a.assignment_id
                       where g.test_id = %(t)s and a.status <> 'in_progress') as "submittedAttempts" """,  # noqa: S608  # a constant, no input
            {"t": test_id},
        ).fetchall()
        return head

    def history_versions(self, test_id: UUID) -> list[Row]:
        return self.tx.execute(
            """select v.id, v.version, v.approved_at as "approvedAt",
                      array(select n.question_number from keys.answer_key_items n
                            join keys.answer_key_items o on o.version_id = p.id
                              and o.question_number = n.question_number
                            where n.version_id = v.id and n.answers <> o.answers
                            order by n.question_number) as questions
               from keys.answer_key_versions v
               join keys.answer_key_versions p on p.test_id = v.test_id and p.version = v.version - 1
               where v.test_id = %s and v.approved_at is not null order by v.version desc""",
            (test_id,),
        ).fetchall()

    def history_regrades(self, test_id: UUID) -> list[Row]:
        # A regrade is a run whose key differs from the run before it: a first submission has no run before.
        return self.tx.execute(
            """select r.key_version_id, a.id as "attemptId", u.display_name as "studentName",
                      g.id as "assignmentId", t.title || ' · ' || c.name as "assignmentTitle",
                      g.opens_at as "assignmentOpensAt", a.number as "attemptNumber",
                      p.correct as old_correct, p.total as old_total, p.band as old_band,
                      r.correct as new_correct, r.total as new_total, r.band as new_band
               from keys.grading_runs r
               join keys.grading_runs p on p.attempt_id = r.attempt_id and p.run = r.run - 1
                 and p.key_version_id <> r.key_version_id
               join attempts a on a.id = r.attempt_id
               join assignments g on g.id = a.assignment_id
               join tests t on t.id = g.test_id
               join classes c on c.id = g.class_id
               join users u on u.id = a.student_id
               where g.test_id = %s
               order by u.display_name, u.id, g.opens_at, g.id, a.number""",
            (test_id,),
        ).fetchall()

    def scan(self, test_id: UUID) -> Row | None:
        return self.tx.execute(
            f"""select j.state, j.error_code as "errorCode"
                from ocr_jobs j join test_assets a on a.id = j.asset_id
                where a.test_id = %s and a.kind = 'key_source' and {VISIBLE_JOB}
                order by j.created_at desc limit 1""",  # noqa: S608  # a constant, no input
            (test_id,),
        ).fetchone()

    def source(self, test_id: UUID) -> Row | None:
        return self.tx.execute(
            """select kind, page_count as "pageCount", has_text_layer as "hasTextLayer",
                      id::text as revision
               from test_assets where test_id = %s and kind = 'key_source'""",
            (test_id,),
        ).fetchone()
