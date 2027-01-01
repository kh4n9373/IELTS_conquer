"""Classes and members in PostgreSQL. Row-level security hides what the caller may not see."""

from datetime import datetime
from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ports import Row

COLUMNS = 'id, name, status, created_at as "createdAt"'
TEACHER_COLUMNS = 'c.id, c.name, c.status, c.created_at as "createdAt", ct.role as "myRole"'


class PostgresClasses:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def all(self, *, include_role: bool = False) -> list[Row]:
        if include_role:
            return self.tx.execute(
                f"""select {TEACHER_COLUMNS}
                    from classes c
                    join class_teachers ct on ct.class_id = c.id and ct.teacher_id = app.user_id()
                    order by c.created_at desc"""  # noqa: S608
            ).fetchall()
        return self.tx.execute(f"select {COLUMNS} from classes order by created_at desc").fetchall()  # noqa: S608

    def find(self, class_id: UUID, *, include_role: bool = False) -> Row | None:
        if include_role:
            return self.tx.execute(
                f"""select {TEACHER_COLUMNS}
                    from classes c
                    join class_teachers ct on ct.class_id = c.id and ct.teacher_id = app.user_id()
                    where c.id = %s""",  # noqa: S608
                (class_id,),
            ).fetchone()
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

    def teachers(self, class_id: UUID) -> list[Row]:
        return self.tx.execute(
            """select u.id, u.email, u.display_name as "displayName",
                      ct.role, ct.created_at as "createdAt"
               from class_teachers ct
               join users u on u.id = ct.teacher_id
               where ct.class_id = %s
               order by case when ct.role = 'owner' then 0 else 1 end, ct.created_at, ct.teacher_id""",
            (class_id,),
        ).fetchall()

    def teacher_role(self, class_id: UUID, teacher_id: UUID) -> str | None:
        row = self.tx.execute(
            "select role from class_teachers where class_id = %s and teacher_id = %s",
            (class_id, teacher_id),
        ).fetchone()
        return str(row["role"]) if row else None

    def lookup_teacher_by_email(self, class_id: UUID, email: str) -> Row | None:
        return self.tx.execute(
            "select id, email, display_name, role, status from app.lookup_teacher_by_email(%s, %s)",
            (class_id, email),
        ).fetchone()

    def add_teacher(self, class_id: UUID, teacher_id: UUID) -> datetime:
        [row] = self.tx.execute(
            """insert into class_teachers (class_id, teacher_id, role)
               values (%s, %s, 'co_teacher') returning created_at""",
            (class_id, teacher_id),
        ).fetchall()
        created_at: datetime = row["created_at"]
        return created_at

    def remove_teacher(self, class_id: UUID, teacher_id: UUID) -> bool:
        result = self.tx.execute(
            "delete from class_teachers where class_id = %s and teacher_id = %s and role = 'co_teacher'",
            (class_id, teacher_id),
        )
        return result.rowcount > 0
