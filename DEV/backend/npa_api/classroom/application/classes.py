"""A teacher's classes and who is in them."""

from dataclasses import dataclass
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from .ports import Begin, Row, Work


def lock_active_class(work: Work, class_id: UUID) -> Row:
    cls = work.classes.lock(class_id)
    if cls is None:
        raise DomainError("not_found")
    if cls["status"] != "active":
        raise DomainError("class_archived")
    return cls


@dataclass(frozen=True)
class ClassQueries:
    begin: Begin
    now: Clock

    def all(self, identity: Identity) -> list[Row]:
        with self.begin(identity) as work:
            return work.classes.all()

    def one(self, identity: Identity, class_id: UUID) -> Row:
        """Members and invites are for the teacher only."""
        with self.begin(identity) as work:
            cls = work.classes.find(class_id)
            if cls is None:
                raise DomainError("not_found")
            if identity.role != "teacher":
                return cls
            return {
                **cls,
                "members": work.classes.members(class_id),
                "invites": work.invites.usable(class_id, self.now()),
            }


@dataclass(frozen=True)
class CreateClass:
    begin: Begin

    def __call__(self, identity: Identity, name: str) -> Row:
        with self.begin(identity) as work:
            cls = work.classes.create(identity.user_id, name)
            work.audit(action="class.create", entity="class", entity_id=cls["id"], after={"name": name})
            return cls


@dataclass(frozen=True)
class RenameClass:
    begin: Begin

    def __call__(self, identity: Identity, class_id: UUID, name: str) -> Row:
        with self.begin(identity) as work:
            before = lock_active_class(work, class_id)
            cls = work.classes.rename(class_id, name)
            work.audit(
                action="class.update",
                entity="class",
                entity_id=class_id,
                before={"name": before["name"]},
                after={"name": name},
            )
            return cls


@dataclass(frozen=True)
class ArchiveClass:
    begin: Begin

    def __call__(self, identity: Identity, class_id: UUID) -> None:
        with self.begin(identity) as work:
            cls = work.classes.lock(class_id)
            if cls is None:
                raise DomainError("not_found")
            if cls["status"] == "archived":
                return
            work.classes.archive(class_id)
            work.audit(action="class.archive", entity="class", entity_id=class_id)


@dataclass(frozen=True)
class RemoveStudent:
    """Also from an archived class."""

    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, class_id: UUID, student_id: UUID) -> None:
        with self.begin(identity) as work:
            if not work.classes.remove_member(class_id, student_id, self.now()):
                raise DomainError("not_found")
            work.audit(
                action="class.remove_student",
                entity="class",
                entity_id=class_id,
                after={"studentId": str(student_id)},
            )
