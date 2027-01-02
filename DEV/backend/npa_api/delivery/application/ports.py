"""What the use cases need from outside. `bootstrap.py` supplies the real thing."""

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from ...grading.domain.run import AnswerSheet, GradingRun
from ...shared.application.audit import Audit
from ...shared.domain.identity import Identity
from ..domain.assignment import Assignment, Settings
from ..domain.attempt import FinishedBy, OpenAttempt
from ..domain.release import ReleaseFacts

Row = dict[str, Any]


class AssignmentStore(Protocol):
    """Writes, and the reads a write decides on."""

    def test_status(self, test_id: UUID) -> str | None: ...

    def lock_class(self, class_id: UUID) -> str | None:
        """Its status. The class cannot be archived until the transaction ends."""
        ...

    def class_members(self, class_id: UUID) -> set[UUID]: ...

    def add(self, *, test_id: UUID, class_id: UUID, settings: Settings, recipients: set[UUID]) -> UUID: ...

    def lock(self, assignment_id: UUID) -> Assignment | None:
        """No student can start an attempt until the transaction ends."""
        ...

    def save(self, assignment_id: UUID, settings: Settings) -> None: ...

    def cancel(self, assignment_id: UUID, at: datetime) -> None: ...


class AssignmentRows(Protocol):
    """Plain rows for the screens, named as in the response."""

    def all(self) -> list[Row]: ...

    def one(self, assignment_id: UUID) -> Row | None: ...

    def students(self, assignment_id: UUID) -> list[Row]: ...

    def mine(self) -> list[Row]: ...

    def my_titles(self) -> dict[UUID, Row]: ...


@dataclass(frozen=True)
class Work:
    """One transaction under the caller's identity: everything is written, or nothing."""

    assignments: AssignmentStore
    rows: AssignmentRows
    request_explanations: Callable[[UUID], None]  # takes the test id; written later, in the background
    audit: Audit


Begin = Callable[[Identity], AbstractContextManager[Work]]


@dataclass(frozen=True)
class Answer:
    number: int
    value: str
    marked: bool  # for review
    seq: int  # a lower or equal one never overwrites a newer answer


class AttemptStore(Protocol):
    """One transaction under the student's identity. Every method refuses an attempt that is not the
    student's own, and one of a class the student was removed from."""

    def start(self, assignment_id: UUID, at: datetime, device: str) -> tuple[UUID, str]: ...

    def claim(self, attempt_id: UUID, at: datetime) -> str:
        """A new writer token. The one before stops working."""
        ...

    def room(self, attempt_id: UUID, at: datetime) -> Row: ...

    def pdf_key(self, attempt_id: UUID, at: datetime) -> str: ...

    def save(self, attempt_id: UUID, token: str, answers: Sequence[Answer], at: datetime) -> Row:
        """Locks the attempt, so answers never slip in while it is being graded."""
        ...

    def writer_token(self, attempt_id: UUID) -> str | None: ...

    def outcome(self, attempt_id: UUID) -> Row:
        """Its status and when it was finished. Asks only that it is the student's own."""
        ...


BeginAttempt = Callable[[Identity], AbstractContextManager[AttemptStore]]
SignUrl = Callable[[str, int], str]  # storage key and seconds


class SettlingWork(Protocol):
    """One system transaction, without an identity: it reads the answer key, so no student may run it."""

    def due(self, cutoff: datetime, limit: int) -> list[UUID]: ...

    def lock(self, attempt_id: UUID) -> OpenAttempt | None:
        """None when it is already finished. Until the transaction ends nobody else can save to it or
        settle it, and its answer key cannot be corrected."""
        ...

    def store(
        self, attempt_id: UUID, by: FinishedBy, at: datetime, sheet: AnswerSheet, run: GradingRun
    ) -> None: ...


BeginSettling = Callable[[], AbstractContextManager[SettlingWork]]


class RegradeStore(Protocol):
    """Inside the transaction that corrects the key of the test."""

    def finished(self, test_id: UUID, version_id: UUID) -> list[tuple[UUID, AnswerSheet]]:
        """The finished attempts of the test, to be graded with this key version."""
        ...

    def release_facts(self, attempt_ids: Sequence[UUID], cutoff: datetime) -> dict[UUID, ReleaseFacts]: ...

    def store(self, attempt_id: UUID, sheet: AnswerSheet, run: GradingRun, *, released: bool) -> bool:
        """Adds a run and keeps the old ones. Returns whether the score changed. `released`: the student
        could already see the old score."""
        ...
