"""Invites in PostgreSQL. Entering a class goes through functions that check the code themselves."""

from datetime import datetime
from uuid import UUID

from ...identity.domain.consent import TERMS_VERSION
from ...shared.infrastructure.db import Conn, domain_errors
from ..application.ports import NewStudent, Row


class PostgresInvites:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def usable(self, class_id: UUID, now: datetime) -> list[Row]:
        return self.tx.execute(
            """select id, code, expires_at as "expiresAt" from invites
               where class_id = %s and disabled_at is null and expires_at > %s order by created_at desc""",
            (class_id, now),
        ).fetchall()

    def create(self, class_id: UUID, teacher_id: UUID, code: str, expires_at: datetime) -> Row:
        [row] = self.tx.execute(
            """insert into invites (class_id, teacher_id, code, expires_at) values (%s, %s, %s, %s)
               returning id, code, expires_at as "expiresAt\"""",
            (class_id, teacher_id, code, expires_at),
        ).fetchall()
        return row

    def lock(self, invite_id: UUID) -> Row | None:
        return self.tx.execute(
            "select disabled_at from invites where id = %s for update", (invite_id,)
        ).fetchone()

    def disable(self, invite_id: UUID, now: datetime) -> None:
        self.tx.execute("update invites set disabled_at = %s where id = %s", (now, invite_id))

    def join(self, code: str, now: datetime) -> None:
        with domain_errors():
            self.tx.execute("select app.join_class(%s, %s)", (code, now))


class PostgresAdmissions:
    """Through functions that only the system connection may call."""

    def __init__(self, conn: Conn) -> None:
        self.conn = conn

    def class_name(self, code: str, now: datetime) -> str | None:
        row = self.conn.execute("select class_name from app.invite_preview(%s, %s)", (code, now)).fetchone()
        return row["class_name"] if row else None

    def register(self, code: str, student: NewStudent, now: datetime) -> UUID:
        with domain_errors():
            [row] = self.conn.execute(
                "select app.register_student(%s, %s, %s, %s, %s, %s, %s) as id",
                (
                    code,
                    student.email,
                    student.password_hash,
                    student.display_name,
                    student.ai_consent,
                    TERMS_VERSION,
                    now,
                ),
            ).fetchall()
        user_id: UUID = row["id"]
        return user_id
