"""What the use cases need from outside. `bootstrap.py` supplies the real thing."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from ...delivery.domain.release import ReleaseFacts
from ...shared.domain.identity import Identity
from ..domain.feedback import Cause
from ..domain.stats import Graded, Question

Row = dict[str, Any]
SettleIfDue = Callable[[UUID], None]  # in transactions of its own; never fails the request


class ResultRows(Protocol):
    """Shows the answer key to anyone who asks: the use case checks ownership and release first."""

    def result(self, attempt_id: UUID, cutoff: datetime) -> tuple[Row, ReleaseFacts] | None: ...

    def review(self, attempt_id: UUID) -> Row: ...

    def feedback(self, attempt_id: UUID) -> list[Row]:
        """Comments, and the causes of questions that are wrong now."""
        ...


@dataclass(frozen=True)
class SystemWork:
    """One system transaction, without an identity: no student may read the answer key."""

    rows: ResultRows
    request_explanations: Callable[[UUID], None]  # takes the test id; written later, in the background


BeginSystem = Callable[[], AbstractContextManager[SystemWork]]


class TeacherAttempts(Protocol):
    """One transaction under the teacher's identity, which hides every other teacher's attempts."""

    def exists(self, attempt_id: UUID) -> bool: ...

    def student_name(self, attempt_id: UUID) -> str: ...

    def question(self, attempt_id: UUID, number: int) -> tuple[str, bool] | None:
        """The status of the attempt, and whether its test has the question."""
        ...

    def correct(self, attempt_id: UUID, number: int) -> bool | None:
        """The mark in the latest grading. None when there is none."""
        ...

    def save_comment(self, attempt_id: UUID, number: int, text: str, at: datetime) -> None: ...

    def delete_comment(self, attempt_id: UUID, number: int) -> None: ...

    def save_cause(self, attempt_id: UUID, number: int, cause: Cause, at: datetime) -> None: ...

    def delete_cause(self, attempt_id: UUID, number: int) -> None: ...


BeginTeacher = Callable[[Identity], AbstractContextManager[TeacherAttempts]]


@dataclass(frozen=True)
class ClassAttempts:
    """What the statistics are built from: each student's latest graded attempt."""

    questions: list[Question]
    graded: list[Graded]
    duration_seconds: int


class StatsRows(Protocol):
    """One transaction under the teacher's identity."""

    def class_attempts(self, assignment_id: UUID) -> ClassAttempts | None: ...


BeginStats = Callable[[Identity], AbstractContextManager[StatsRows]]
