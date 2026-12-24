"""The rules of an attempt that live in Python. The rest is in SQL functions (docs/adr/0002)."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from ...grading.domain.run import AnswerSheet
from ...shared.domain.errors import DomainError

GRACE_SECONDS = 30  # an answer this long after the deadline still counts
FinishedBy = Literal["student", "auto"]
FINAL_STATUS: dict[FinishedBy, str] = {"student": "submitted", "auto": "auto_submitted"}


def grace_cutoff(now: datetime) -> datetime:
    """An open attempt with a deadline before this is over, even when nobody has settled it yet."""
    return now - timedelta(seconds=GRACE_SECONDS)


@dataclass(frozen=True)
class OpenAttempt:
    student_id: UUID
    deadline_at: datetime
    sheet: AnswerSheet

    def may_finish(self, now: datetime, by: FinishedBy) -> bool:
        """The student may hand in at any time, the system only once the grace period is over."""
        return by == "student" or self.deadline_at < grace_cutoff(now)


def check_writer(held: str | None, given: str) -> None:
    """Only the device that opened the attempt last may write. Nobody holds it before the first claim."""
    if held != given:
        raise DomainError("stale_device")
