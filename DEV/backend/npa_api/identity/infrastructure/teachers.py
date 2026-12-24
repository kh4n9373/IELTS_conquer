from uuid import UUID

from ...shared.infrastructure.db import Conn, domain_errors
from ..application.ports import Row


class PostgresTeachers:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def all(self) -> list[Row]:
        return self.tx.execute(
            """select id, email, display_name as "displayName", status, avatar_url as "avatarUrl",
                 phone, referral_source as "referralSource", created_at as "createdAt"
               from users where role = 'teacher' order by status <> 'pending', created_at"""
        ).fetchall()

    def create(self, email: str, password_hash: str, display_name: str) -> UUID:
        with domain_errors():
            [row] = self.tx.execute(
                "select app.admin_create_teacher(%s, %s, %s) as id", (email, password_hash, display_name)
            ).fetchall()
        teacher_id: UUID = row["id"]
        return teacher_id

    def lock_status(self, teacher_id: UUID) -> str | None:
        row = self.tx.execute(
            "select status from users where id = %s and role = 'teacher' for update", (teacher_id,)
        ).fetchone()
        return row["status"] if row else None

    def set_status(self, teacher_id: UUID, status: str) -> None:
        self.tx.execute("update users set status = %s where id = %s", (status, teacher_id))
