"""Settling in PostgreSQL, through functions that only the system connection may call."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from ...grading.domain.rules import GradableQuestion
from ...grading.domain.run import AnswerSheet, GradingRun
from ...shared.infrastructure.db import Conn
from ..domain.attempt import FINAL_STATUS, FinishedBy, OpenAttempt


def sheet_of(data: dict[str, Any]) -> AnswerSheet:
    """`data` has the shape of app.attempt_lock_for_grading."""
    return AnswerSheet(
        key_version_id=data["keyVersionId"],
        rules=data["rules"],
        test_type=data["testType"],
        questions=[
            GradableQuestion(q["number"], q["type"], q["wordLimit"], q["group"], tuple(q["accepted"]))
            for q in data["questions"]
        ],
        answers={a["number"]: a["value"] for a in data["answers"] if a["value"] is not None},
    )


def run_json(sheet: AnswerSheet, run: GradingRun) -> tuple[str, str]:
    """The run and its items as the JSON that app.attempt_store_grade and _regrade take."""
    accepted = {q.number: q.accepted for q in sheet.questions}
    items = [
        {
            "number": m.number,
            "given": m.given,
            "correct": m.correct,
            "reason": m.reason,
            "accepted": accepted[m.number],
        }
        for m in run.marks
    ]
    head = {
        "keyVersionId": run.key_version_id,
        "rulesVersion": run.rules,
        "testType": run.test_type,
        "correct": run.correct,
        "total": run.total,
        "percent": run.percent,
        "band": run.band,
        "bandTableVersion": run.band_table_version,
    }
    return json.dumps(head), json.dumps(items)


class PostgresSettling:
    def __init__(self, conn: Conn) -> None:
        self.conn = conn

    def due(self, cutoff: datetime, limit: int) -> list[UUID]:
        rows = self.conn.execute("select app.attempt_due(%s, %s) as id", (cutoff, limit))
        return [r["id"] for r in rows]

    def lock(self, attempt_id: UUID) -> OpenAttempt | None:
        [row] = self.conn.execute("select app.attempt_lock_for_grading(%s) as data", (attempt_id,)).fetchall()
        data = row["data"]
        if data is None:
            return None
        return OpenAttempt(
            student_id=UUID(data["studentId"]),
            deadline_at=datetime.fromisoformat(data["deadlineAt"]),
            sheet=sheet_of(data),
        )

    def store(
        self, attempt_id: UUID, by: FinishedBy, at: datetime, sheet: AnswerSheet, run: GradingRun
    ) -> None:
        self.conn.execute(
            "select app.attempt_store_grade(%s, %s, %s, %s::jsonb, %s::jsonb)",
            (attempt_id, FINAL_STATUS[by], at, *run_json(sheet, run)),
        )
