"""The reading text of a finished attempt, for the student who took it."""

from typing import Any
from uuid import UUID

from ...shared.infrastructure.db import Conn


def attempt_passages(tx: Conn, attempt_id: UUID) -> list[dict[str, Any]]:
    """Per section its question numbers and text. Empty unless the attempt is the caller's own and over."""
    [row] = tx.execute("select app.attempt_passages(%s) as out", (attempt_id,)).fetchall()
    passages: list[dict[str, Any]] = row["out"]
    return passages
