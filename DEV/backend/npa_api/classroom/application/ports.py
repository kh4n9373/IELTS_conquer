"""What the use cases need from outside. `bootstrap.py` supplies the real thing."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from ...shared.application.audit import Audit
from ...shared.domain.identity import Identity

Row = dict[str, Any]


class Classes(Protocol):
    """Only the classes the caller may see: a teacher's own, or those a student is in now."""

    def all(self, *, include_role: bool = False, include_permissions: bool = False) -> list[Row]: ...

    def find(
        self, class_id: UUID, *, include_role: bool = False, include_permissions: bool = False
    ) -> Row | None: ...

    def find_for_invite(self, class_id: UUID) -> Row | None:
        """Class metadata and `members.invite` flag for an enrolled student."""
        ...

    def create(self, teacher_id: UUID, name: str) -> Row: ...

    def lock(self, class_id: UUID) -> Row | None:
        """Holds the class, so it cannot be archived or renamed before this change is written."""
        ...

    def rename(self, class_id: UUID, name: str) -> Row: ...

    def archive(self, class_id: UUID) -> None: ...

    def members(self, class_id: UUID) -> list[Row]:
        """Without those who were removed."""
        ...

    def remove_member(self, class_id: UUID, student_id: UUID, now: datetime) -> bool:
        """Keeps the record. False when the student is not in the class now."""
        ...

    def update_member_permissions(
        self, class_id: UUID, student_id: UUID, permissions: list[str]
    ) -> list[str] | None: ...

    def teachers(self, class_id: UUID) -> list[Row]: ...

    def teacher_role(self, class_id: UUID, teacher_id: UUID) -> str | None: ...

    def lookup_teacher_by_email(self, class_id: UUID, email: str) -> Row | None: ...

    def add_teacher(self, class_id: UUID, teacher_id: UUID) -> datetime: ...

    def remove_teacher(self, class_id: UUID, teacher_id: UUID) -> bool: ...


class Invites(Protocol):
    def usable(self, class_id: UUID, now: datetime) -> list[Row]: ...

    def create(self, class_id: UUID, teacher_id: UUID, code: str, expires_at: datetime) -> Row: ...

    def lock(self, invite_id: UUID) -> Row | None:
        """Holds the invite, so two requests cannot both disable it."""
        ...

    def disable(self, invite_id: UUID, now: datetime) -> None: ...

    def join(self, code: str, now: datetime) -> None:
        """The calling student enters the class. Does nothing when they are in it already."""
        ...


@dataclass(frozen=True)
class Work:
    """One transaction under the caller's identity."""

    classes: Classes
    invites: Invites
    audit: Audit


Begin = Callable[[Identity], AbstractContextManager[Work]]


@dataclass(frozen=True)
class NewStudent:
    email: str
    password_hash: str
    display_name: str
    ai_consent: bool


class Admissions(Protocol):
    """One system transaction: the visitor has no account yet."""

    def class_name(self, code: str, now: datetime) -> str | None: ...

    def register(self, code: str, student: NewStudent, now: datetime) -> UUID: ...


BeginSystem = Callable[[], AbstractContextManager[Admissions]]
