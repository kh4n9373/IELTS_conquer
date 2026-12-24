"""Assignments in PostgreSQL. Row-level security hides every other teacher's rows."""

from dataclasses import asdict
from datetime import datetime
from uuid import UUID

from ...shared.domain.identity import Identity
from ...shared.infrastructure.db import Conn
from ..domain.assignment import Assignment, Settings


class PostgresAssignments:
    def __init__(self, tx: Conn, identity: Identity) -> None:
        self.tx = tx
        self.teacher_id = identity.user_id

    def test_status(self, test_id: UUID) -> str | None:
        row = self.tx.execute("select status from tests where id = %s", (test_id,)).fetchone()
        return row["status"] if row else None

    def lock_class(self, class_id: UUID) -> str | None:
        row = self.tx.execute("select status from classes where id = %s for update", (class_id,)).fetchone()
        return row["status"] if row else None

    def class_members(self, class_id: UUID) -> set[UUID]:
        rows = self.tx.execute(
            "select student_id from class_members where class_id = %s and removed_at is null", (class_id,)
        )
        return {r["student_id"] for r in rows}

    def add(self, *, test_id: UUID, class_id: UUID, settings: Settings, recipients: set[UUID]) -> UUID:
        [created] = self.tx.execute(
            """insert into assignments
                 (teacher_id, test_id, class_id, opens_at, due_at, max_attempts, mode,
                  release_policy, release_at)
               values (%(teacher_id)s, %(test_id)s, %(class_id)s, %(opens_at)s, %(due_at)s,
                       %(max_attempts)s, %(mode)s, %(release_policy)s, %(release_at)s) returning id""",
            asdict(settings) | {"teacher_id": self.teacher_id, "test_id": test_id, "class_id": class_id},
        ).fetchall()
        assignment_id: UUID = created["id"]
        for student in sorted(recipients, key=str):
            self.tx.execute(
                "insert into assignment_recipients (assignment_id, teacher_id, student_id)"
                " values (%s, %s, %s)",
                (assignment_id, self.teacher_id, student),
            )
        return assignment_id

    def lock(self, assignment_id: UUID) -> Assignment | None:
        row = self.tx.execute(
            "select * from assignments where id = %s for update", (assignment_id,)
        ).fetchone()
        if row is None:
            return None
        # A second statement, so it sees an attempt committed while the first one waited for the lock.
        [found] = self.tx.execute(
            """select exists (select 1 from attempts where assignment_id = %(id)s) as started,
                      (select count(*) from assignment_recipients
                        where assignment_id = %(id)s)::int as recipients""",
            {"id": assignment_id},
        ).fetchall()
        return Assignment(
            settings=Settings(
                opens_at=row["opens_at"],
                due_at=row["due_at"],
                max_attempts=row["max_attempts"],
                mode=row["mode"],
                release_policy=row["release_policy"],
                release_at=row["release_at"],
            ),
            recipients=found["recipients"],
            cancelled_at=row["cancelled_at"],
            started=found["started"],
        )

    def save(self, assignment_id: UUID, settings: Settings) -> None:
        self.tx.execute(
            """update assignments set opens_at = %(opens_at)s, due_at = %(due_at)s,
                 max_attempts = %(max_attempts)s, mode = %(mode)s,
                 release_policy = %(release_policy)s, release_at = %(release_at)s where id = %(id)s""",
            asdict(settings) | {"id": assignment_id},
        )

    def cancel(self, assignment_id: UUID, at: datetime) -> None:
        self.tx.execute("update assignments set cancelled_at = %s where id = %s", (at, assignment_id))
