"""What the use cases need from outside. `bootstrap.py` supplies the real thing."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from ...shared.domain.identity import Identity
from ..domain.assignment import Assignment, Settings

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


class Audit(Protocol):
    def __call__(
        self, *, action: str, entity: str, entity_id: UUID | str, before: Any = None, after: Any = None
    ) -> None: ...


@dataclass(frozen=True)
class Work:
    """One transaction under the caller's identity: everything is written, or nothing."""

    assignments: AssignmentStore
    rows: AssignmentRows
    request_explanations: Callable[[UUID], None]  # takes the test id; written later, in the background
    audit: Audit


Begin = Callable[[Identity], AbstractContextManager[Work]]
