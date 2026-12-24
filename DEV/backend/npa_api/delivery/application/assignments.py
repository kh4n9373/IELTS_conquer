"""Create, change and cancel an assignment. One class per action, one transaction per call."""

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.assignment import Mode, ReleasePolicy, Settings, choose_recipients, default_release
from .assignment_queries import load
from .ports import Begin, Row


@dataclass(frozen=True)
class NewAssignment:
    test_id: UUID
    class_id: UUID
    student_ids: list[UUID] | None  # None: the whole class
    opens_at: datetime
    due_at: datetime
    max_attempts: int
    mode: Mode
    release_policy: ReleasePolicy | None  # None: the default for this number of attempts
    release_at: datetime | None


@dataclass(frozen=True)
class CreateAssignment:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, new: NewAssignment) -> Row:
        with self.begin(identity) as work:
            test_status = work.assignments.test_status(new.test_id)
            if test_status is None:
                raise DomainError("not_found")
            class_status = work.assignments.lock_class(new.class_id)
            if class_status is None:
                raise DomainError("not_found")
            if class_status != "active":
                raise DomainError("class_archived")
            if test_status != "published":
                raise DomainError("test_not_published")
            recipients = choose_recipients(work.assignments.class_members(new.class_id), new.student_ids)
            settings = Settings(
                opens_at=new.opens_at,
                due_at=new.due_at,
                max_attempts=new.max_attempts,
                mode=new.mode,
                release_policy=new.release_policy or default_release(new.max_attempts),
                release_at=new.release_at,
            )
            settings.check(len(recipients))
            assignment_id = work.assignments.add(
                test_id=new.test_id, class_id=new.class_id, settings=settings, recipients=recipients
            )
            work.request_explanations(new.test_id)
            work.audit(
                action="assignment.create",
                entity="assignment",
                entity_id=assignment_id,
                after={
                    "testId": str(new.test_id),
                    "classId": str(new.class_id),
                    "recipients": len(recipients),
                },
            )
            return load(work, assignment_id, self.now())


@dataclass(frozen=True)
class UpdateAssignment:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, assignment_id: UUID, changes: dict[str, Any]) -> Row:
        """`changes` holds only the `Settings` fields the teacher sent."""
        with self.begin(identity) as work:
            assignment = work.assignments.lock(assignment_id)
            if assignment is None:
                raise DomainError("not_found")
            settings = assignment.changed(changes)
            work.assignments.save(assignment_id, settings)
            work.audit(
                action="assignment.update",
                entity="assignment",
                entity_id=assignment_id,
                before=_texts(assignment.settings),
                after=_texts(settings),
            )
            return load(work, assignment_id, self.now())


@dataclass(frozen=True)
class CancelAssignment:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, assignment_id: UUID) -> None:
        with self.begin(identity) as work:
            assignment = work.assignments.lock(assignment_id)
            if assignment is None:
                raise DomainError("not_found")
            if assignment.cancelled_at is not None:
                return  # a second click is not an error
            assignment.require_editable()
            work.assignments.cancel(assignment_id, self.now())
            work.audit(action="assignment.cancel", entity="assignment", entity_id=assignment_id)


def _texts(settings: Settings) -> dict[str, str]:
    return {name: str(value) for name, value in asdict(settings).items()}
