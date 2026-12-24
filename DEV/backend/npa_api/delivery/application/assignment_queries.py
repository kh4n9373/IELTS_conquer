"""What the assignment screens show. Reads rows directly, without building an `Assignment`."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.assignment import Status, status_at
from .ports import Begin, Row, Work


def load(work: Work, assignment_id: UUID, now: datetime) -> Row:
    row = work.rows.one(assignment_id)
    if row is None:
        raise DomainError("not_found")
    return row | {"status": _status(row, now)}


@dataclass(frozen=True)
class AssignmentQueries:
    begin: Begin
    now: Clock

    def all(self, identity: Identity) -> list[Row]:
        with self.begin(identity) as work:
            return [row | {"status": _status(row, self.now())} for row in work.rows.all()]

    def one(self, identity: Identity, assignment_id: UUID) -> Row:
        with self.begin(identity) as work:
            out = load(work, assignment_id, self.now())
            return out | {"students": [_student(row) for row in work.rows.students(assignment_id)]}

    def mine(self, identity: Identity) -> list[Row]:
        with self.begin(identity) as work:
            rows, titles = work.rows.mine(), work.rows.my_titles()
            return [_for_student(row, titles.get(row["id"], {}), self.now()) for row in rows]


def _status(row: Row, now: datetime) -> Status:
    return status_at(now, opens_at=row["opensAt"], due_at=row["dueAt"], cancelled_at=row["cancelledAt"])


def _student(row: Row) -> Row:
    return {
        "id": row["id"],
        "name": row["name"],
        "state": "in_progress" if row["open"] else "submitted" if row["attempts"] else "not_started",
        "attempts": row["attempts"],
        "lateCount": row["lateCount"],
        "late": row["late"],
    }


def _for_student(row: Row, title: Row, now: datetime) -> Row:
    # Allowlist: no test id, key, release setting or other recipient ever reaches a student.
    return {
        "id": row["id"],
        "className": row["className"],
        "opensAt": row["opensAt"],
        "dueAt": row["dueAt"],
        "maxAttempts": row["maxAttempts"],
        "mode": row["mode"],
        "attemptsUsed": row["attemptsUsed"],
        "inProgress": row["inProgress"],
        "latestAttemptId": row["latestAttemptId"],
        "status": _status(row, now),
        "testTitle": title.get("title"),
        "durationMinutes": title.get("duration_minutes"),
    }
