"""Comments and causes in PostgreSQL. Row-level security hides every other teacher's rows."""

from datetime import datetime
from uuid import UUID

from ...shared.domain.identity import Identity
from ...shared.infrastructure.db import Conn
from ..domain.feedback import Cause


class PostgresTeacherAttempts:
    def __init__(self, tx: Conn, identity: Identity) -> None:
        self.tx = tx
        self.teacher_id = identity.user_id

    def exists(self, attempt_id: UUID) -> bool:
        return self.tx.execute("select 1 from attempts where id = %s", (attempt_id,)).fetchone() is not None

    def student_name(self, attempt_id: UUID) -> str:
        [row] = self.tx.execute(
            """select u.display_name from attempts a join users u on u.id = a.student_id
               where a.id = %s""",
            (attempt_id,),
        ).fetchall()
        return str(row["display_name"])

    def question(self, attempt_id: UUID, number: int) -> tuple[str, bool] | None:
        row = self.tx.execute(
            """select a.status, exists (select 1 from assignments g join questions q on q.test_id = g.test_id
                                        where g.id = a.assignment_id and q.number = %s) as known
               from attempts a where a.id = %s""",
            (number, attempt_id),
        ).fetchone()
        return (row["status"], row["known"]) if row else None

    def correct(self, attempt_id: UUID, number: int) -> bool | None:
        row = self.tx.execute(
            """select i.correct from keys.grading_runs r
               left join keys.grading_items i on i.run_id = r.id and i.question_number = %s
               where r.attempt_id = %s order by r.run desc limit 1""",
            (number, attempt_id),
        ).fetchone()
        return row["correct"] if row else None

    def save_comment(self, attempt_id: UUID, number: int, text: str, at: datetime) -> None:
        self.tx.execute(
            """insert into attempt_comments (attempt_id, teacher_id, question_number, body, updated_at)
               values (%s, %s, %s, %s, %s)
               on conflict (attempt_id, question_number)
               do update set body = excluded.body, updated_at = excluded.updated_at""",
            (attempt_id, self.teacher_id, number, text, at),
        )

    def delete_comment(self, attempt_id: UUID, number: int) -> None:
        self.tx.execute(
            "delete from attempt_comments where attempt_id = %s and question_number = %s",
            (attempt_id, number),
        )

    def save_cause(self, attempt_id: UUID, number: int, cause: Cause, at: datetime) -> None:
        self.tx.execute(
            """insert into attempt_error_causes (attempt_id, teacher_id, question_number, cause, updated_at)
               values (%s, %s, %s, %s, %s)
               on conflict (attempt_id, question_number)
               do update set cause = excluded.cause, updated_at = excluded.updated_at""",
            (attempt_id, self.teacher_id, number, cause, at),
        )

    def delete_cause(self, attempt_id: UUID, number: int) -> None:
        self.tx.execute(
            "delete from attempt_error_causes where attempt_id = %s and question_number = %s",
            (attempt_id, number),
        )
