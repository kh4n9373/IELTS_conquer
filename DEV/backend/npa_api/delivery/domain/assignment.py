"""The rules of an assignment. Pure: no database, no HTTP."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from ...shared.domain.errors import DomainError

Mode = Literal["exam", "practice"]
ReleasePolicy = Literal["after_submit", "after_last", "scheduled"]
Status = Literal["upcoming", "open", "closed", "cancelled"]


@dataclass(frozen=True)
class Settings:
    """What the teacher chooses, and may change until the first attempt."""

    opens_at: datetime
    due_at: datetime
    max_attempts: int
    mode: Mode
    release_policy: ReleasePolicy
    release_at: datetime | None

    def check(self, recipients: int) -> None:
        scheduled = self.release_policy == "scheduled"
        if self.due_at <= self.opens_at or scheduled != (self.release_at is not None):
            raise DomainError("invalid_input")
        if self.release_policy == "after_submit" and self.mode == "exam" and self.max_attempts > 1:
            raise DomainError("invalid_release")
        # Before the due time, a release would show the key to someone who can still answer.
        shared = self.max_attempts > 1 or recipients > 1
        if self.release_at is not None and self.release_at < self.due_at and shared:
            raise DomainError("invalid_release")


@dataclass(frozen=True)
class Assignment:
    settings: Settings
    recipients: int
    cancelled_at: datetime | None
    started: bool  # at least one student has an attempt

    def require_editable(self) -> None:
        if self.cancelled_at is not None:
            raise DomainError("assignment_cancelled")
        if self.started:
            raise DomainError("assignment_started")

    def changed(self, changes: Mapping[str, Any]) -> Settings:
        """The new settings. `changes` holds only the fields the teacher sent."""
        self.require_editable()
        new = replace(self.settings, **changes)
        if new.release_policy != "scheduled" and "release_at" not in changes:
            new = replace(new, release_at=None)
        new.check(self.recipients)
        return new


def default_release(max_attempts: int) -> ReleasePolicy:
    return "after_submit" if max_attempts == 1 else "after_last"


def check_can_assign(*, test_status: str, class_status: str) -> None:
    if class_status != "active":
        raise DomainError("class_archived")
    if test_status != "published":
        raise DomainError("test_not_published")


def choose_recipients(members: set[UUID], chosen: Collection[UUID] | None) -> set[UUID]:
    """The whole class when the teacher chose nobody in particular."""
    recipients = members if chosen is None else set(chosen)
    if not recipients:
        raise DomainError("no_students")
    if not recipients <= members:
        raise DomainError("invalid_student")
    return recipients


def status_at(
    now: datetime, *, opens_at: datetime, due_at: datetime, cancelled_at: datetime | None
) -> Status:
    if cancelled_at is not None:
        return "cancelled"
    if now < opens_at:
        return "upcoming"
    return "open" if now < due_at else "closed"
