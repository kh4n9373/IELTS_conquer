"""Classes and members in PostgreSQL. Row-level security hides what the caller may not see."""

from datetime import datetime
from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ports import Row

COLUMNS = 'id, name, status, created_at as "createdAt"'


class PostgresClasses:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def all(self) -> list[Row]:
        return self.tx.execute(f"select {COLUMNS} from classes order by created_at desc").fetchall()  # noqa: S608

    def find(self, class_id: UUID) -> Row | None:
        return self.tx.execute(f"select {COLUMNS} from classes where id = %s", (class_id,)).fetchone()  # noqa: S608

    def create(self, teacher_id: UUID, name: str) -> Row:
        [row] = self.tx.execute(
            f"insert into classes (teacher_id, name) values (%s, %s) returning {COLUMNS}",  # noqa: S608
            (teacher_id, name),
        ).fetchall()
        return row

    def lock(self, class_id: UUID) -> Row | None:
        return self.tx.execute(
            "select teacher_id, name, status from classes where id = %s for update", (class_id,)
        ).fetchone()

    def rename(self, class_id: UUID, name: str) -> Row:
        [row] = self.tx.execute(
            f"update classes set name = %s where id = %s returning {COLUMNS}",  # noqa: S608
            (name, class_id),
        ).fetchall()
        return row

    def archive(self, class_id: UUID) -> None:
        self.tx.execute("update classes set status = 'archived' where id = %s", (class_id,))

    def members(self, class_id: UUID) -> list[Row]:
        return self.tx.execute(
            """select u.id, u.email, u.display_name as "displayName", m.joined_at as "joinedAt"
               from class_members m join users u on u.id = m.student_id
               where m.class_id = %s and m.removed_at is null order by m.joined_at""",
            (class_id,),
        ).fetchall()

    def remove_member(self, class_id: UUID, student_id: UUID, now: datetime) -> bool:
        result = self.tx.execute(
            """update class_members set removed_at = %s
               where class_id = %s and student_id = %s and removed_at is null""",
            (now, class_id, student_id),
        )
        return result.rowcount > 0
