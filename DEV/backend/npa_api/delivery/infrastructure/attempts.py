"""Attempts in PostgreSQL. The functions check the student, the class, the times and the writer token."""

import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any
from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ports import Answer, Row
from ..domain.attempt import GRACE_SECONDS


def has_open_attempt(tx: Conn, cutoff: datetime, *, mode: str | None = None) -> bool:
    """Whether the caller has an attempt in progress with a deadline at `cutoff` or later."""
    if mode is None:
        found = tx.execute(
            """select 1 from attempts where student_id = app.user_id()
               and status = 'in_progress' and deadline_at >= %s limit 1""",
            (cutoff,),
        ).fetchone()
    else:
        found = tx.execute(
            """select 1 from attempts where student_id = app.user_id()
               and status = 'in_progress' and mode = %s and deadline_at >= %s limit 1""",
            (mode, cutoff),
        ).fetchone()
    return found is not None


def has_open_exam_attempt(tx: Conn, cutoff: datetime) -> bool:
    """True iff the caller has an in-progress `exam` attempt within deadline + grace."""
    return has_open_attempt(tx, cutoff, mode="exam")


class PostgresAttempts:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def start(self, assignment_id: UUID, at: datetime, device: str) -> tuple[UUID, str]:
        attempt_id: UUID = self._call(
            "select app.attempt_start(%s, %s, %s) as out", assignment_id, at, device
        )
        mode: str = self._call("select mode as out from assignments where id = %s", assignment_id)
        return attempt_id, mode

    def claim(self, attempt_id: UUID, at: datetime) -> str:
        token: str = self._call("select app.attempt_claim(%s, %s) as out", attempt_id, at)
        return token

    def room(self, attempt_id: UUID, at: datetime) -> Row:
        room: Row = self._call("select app.attempt_room(%s, %s) as out", attempt_id, at)
        return room

    def pdf_key(self, attempt_id: UUID, at: datetime) -> str:
        key: str = self._call("select app.attempt_pdf_key(%s, %s) as out", attempt_id, at)
        return key

    def save(self, attempt_id: UUID, token: str, answers: Sequence[Answer], at: datetime) -> Row:
        items = json.dumps([asdict(a) for a in answers])
        result: Row = self._call(
            "select app.attempt_save(%s, %s, %s::jsonb, %s, %s) as out",
            *(attempt_id, token, items, at, GRACE_SECONDS),
        )
        return result

    def writer_token(self, attempt_id: UUID) -> str | None:
        self.tx.execute("select app.attempt_assert_active(%s)", (attempt_id,))  # 404 not own, 403 removed
        token: str | None = self._call("select writer_token as out from attempts where id = %s", attempt_id)
        return token

    def outcome(self, attempt_id: UUID) -> Row:
        [row] = self.tx.execute(
            """select status, finalized_at as "finalizedAt" from attempts where id = %s""", (attempt_id,)
        ).fetchall()
        return row

    def _call(self, sql: str, *params: Any) -> Any:
        [row] = self.tx.execute(sql, params).fetchall()
        return row["out"]
