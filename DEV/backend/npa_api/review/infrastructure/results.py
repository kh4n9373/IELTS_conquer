"""Results in PostgreSQL, through functions that only the system connection may call."""

from datetime import datetime
from typing import Any
from uuid import UUID

from ...delivery.domain.release import ReleaseFacts
from ...delivery.infrastructure.release import facts_of
from ...shared.infrastructure.db import Conn
from ..application.ports import Row


class PostgresResults:
    def __init__(self, conn: Conn) -> None:
        self.conn = conn

    def result(self, attempt_id: UUID, cutoff: datetime) -> tuple[Row, ReleaseFacts] | None:
        row: Row | None = self._call("select app.attempt_result_row(%s, %s) as out", attempt_id, cutoff)
        return (row, facts_of(row)) if row else None

    def review(self, attempt_id: UUID) -> Row:
        row: Row = self._call("select app.attempt_review_row(%s) as out", attempt_id)
        return row

    def feedback(self, attempt_id: UUID) -> list[Row]:
        rows: list[Row] = self._call("select app.attempt_feedback(%s) as out", attempt_id)
        return rows

    def _call(self, sql: str, *params: Any) -> Any:
        [row] = self.conn.execute(sql, params).fetchall()
        return row["out"]
