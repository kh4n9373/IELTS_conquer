"""Rows for the assignment screens, named as in the response."""

from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ports import Row

SELECT = """select g.id, g.test_id as "testId", t.title as "testTitle", g.class_id as "classId",
  c.name as "className", g.opens_at as "opensAt", g.due_at as "dueAt", g.max_attempts as "maxAttempts",
  g.mode, g.release_policy as "releasePolicy", g.release_at as "releaseAt", g.cancelled_at as "cancelledAt",
  g.created_at as "createdAt", (g.is_trial or c.is_trial) as "isTrial",
  (select count(*) from assignment_recipients r where r.assignment_id = g.id)::int as "recipientCount"
  from assignments g join tests t on t.id = g.test_id join classes c on c.id = g.class_id"""


class PostgresAssignmentRows:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    # noqa S608 below: SELECT is a constant, no input is interpolated.

    def all(self) -> list[Row]:
        return self.tx.execute(f"{SELECT} order by g.created_at desc").fetchall()  # noqa: S608

    def one(self, assignment_id: UUID) -> Row | None:
        return self.tx.execute(f"{SELECT} where g.id = %s", (assignment_id,)).fetchone()  # noqa: S608

    def students(self, assignment_id: UUID) -> list[Row]:
        return self.tx.execute(
            """select u.id, u.display_name as name,
                      (select count(*) from attempts a where a.assignment_id = r.assignment_id
                        and a.student_id = r.student_id)::int as attempts,
                      exists (select 1 from attempts a where a.assignment_id = r.assignment_id
                               and a.student_id = r.student_id and a.status = 'in_progress') as open,
                      (select count(*) from late_answers l join attempts a on a.id = l.attempt_id
                        where a.assignment_id = r.assignment_id
                        and a.student_id = r.student_id)::int as "lateCount",
                      coalesce((select jsonb_agg(jsonb_build_object('number', l.question_number,
                                'value', l.value) order by l.received_at, l.question_number)
                                from late_answers l join attempts a on a.id = l.attempt_id
                                where a.assignment_id = r.assignment_id and a.student_id = r.student_id),
                               '[]'::jsonb) as late
               from assignment_recipients r join users u on u.id = r.student_id
               where r.assignment_id = %s order by u.display_name, u.id""",
            (assignment_id,),
        ).fetchall()

    def mine(self) -> list[Row]:
        return self.tx.execute(
            """select g.id, c.name as "className", g.opens_at as "opensAt", g.due_at as "dueAt",
                      g.max_attempts as "maxAttempts", g.mode, g.cancelled_at as "cancelledAt",
                      (select count(*) from attempts a
                        where a.assignment_id = g.id and a.student_id = app.user_id())::int as "attemptsUsed",
                      exists (select 1 from attempts a where a.assignment_id = g.id
                               and a.student_id = app.user_id() and a.status = 'in_progress') as "inProgress",
                      (select a.id from attempts a where a.assignment_id = g.id
                        and a.student_id = app.user_id() order by a.number desc limit 1) as "latestAttemptId"
               from assignments g left join classes c on c.id = g.class_id
               order by g.opens_at desc"""
        ).fetchall()

    def my_titles(self) -> dict[UUID, Row]:
        rows = self.tx.execute("select * from app.my_assignment_titles()")
        return {r["assignment_id"]: r for r in rows}
