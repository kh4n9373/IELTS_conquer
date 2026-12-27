"""Grading again in PostgreSQL, inside the teacher's transaction that corrects the key."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from ...grading.domain.run import AnswerSheet, GradingRun
from ...shared.infrastructure.db import Conn
from ..domain.release import ReleaseFacts
from .release import facts_of
from .settling import run_json, sheet_of


class PostgresRegrade:
    def __init__(self, tx: Conn, plain: Conn) -> None:
        """`plain` is a connection without an identity, the only role that may read release facts. It does
        not see what `tx` has written, so nothing else is read there."""
        self.tx = tx
        self.plain = plain

    def finished(self, test_id: UUID, version_id: UUID) -> list[tuple[UUID, AnswerSheet]]:
        [test] = self.tx.execute(
            "select test_type, grading_rules from tests where id = %s", (test_id,)
        ).fetchall()
        questions = self.tx.execute(
            """select q.number, q.question_type as type, q.word_limit as "wordLimit",
                      q.answer_group as "group", coalesce(k.answers, '{}') as accepted, q.options
               from questions q
               left join keys.answer_key_items k on k.version_id = %s and k.question_number = q.number
               where q.test_id = %s order by q.number""",
            (version_id, test_id),
        ).fetchall()
        attempts = self.tx.execute(
            """select a.id, coalesce((select jsonb_agg(jsonb_build_object('number', x.question_number,
                                                                         'value', x.value))
                                      from attempt_answers x where x.attempt_id = a.id), '[]') as answers
               from attempts a join assignments g on g.id = a.assignment_id
               where g.test_id = %s and a.status <> 'in_progress' order by a.id""",
            (test_id,),
        ).fetchall()
        head = {
            "keyVersionId": str(version_id),
            "rules": test["grading_rules"],
            "testType": test["test_type"],
            "questions": questions,
        }
        return [(a["id"], sheet_of(head | {"answers": a["answers"]})) for a in attempts]

    def release_facts(self, attempt_ids: Sequence[UUID], cutoff: datetime) -> dict[UUID, ReleaseFacts]:
        rows = self.plain.execute(
            "select id, app.attempt_result_row(id, %s) as row from unnest(%s::uuid[]) as id",
            (cutoff, list(attempt_ids)),
        )
        return {r["id"]: facts_of(r["row"]) for r in rows}

    def store(self, attempt_id: UUID, sheet: AnswerSheet, run: GradingRun, *, released: bool) -> bool:
        # Not in `domain_errors()`: what this function refuses is an internal fault, never a 404.
        [stored] = self.tx.execute(
            "select app.attempt_store_regrade(%s, %s, %s::jsonb, %s::jsonb) as changed",
            (attempt_id, released, *run_json(sheet, run)),
        ).fetchall()
        changed: bool = stored["changed"]
        return changed
