"""A teacher's classes and who is in them."""

from dataclasses import dataclass
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ...shared.infrastructure.events import CONTROL_CHANNEL, EventPublisher, NoopEventPublisher
from ..domain.permissions import StudentPermission, normalize_permissions
from .ports import Begin, Row, Work


def lock_active_class(work: Work, class_id: UUID) -> Row:
    cls = work.classes.lock(class_id)
    if cls is None:
        raise DomainError("not_found")
    if cls["status"] != "active":
        raise DomainError("class_archived")
    return cls


def _require_owner_or_admin(identity: Identity, cls: Row) -> None:
    if identity.role == "teacher" and cls["teacher_id"] != identity.user_id:
        raise DomainError("forbidden")


@dataclass(frozen=True)
class ClassQueries:
    begin: Begin
    now: Clock

    def all(self, identity: Identity) -> list[Row]:
        with self.begin(identity) as work:
            return work.classes.all(
                include_role=identity.role == "teacher",
                include_permissions=identity.role == "student",
            )

    def one(self, identity: Identity, class_id: UUID) -> Row:
        """Members and invites are for the teacher only."""
        with self.begin(identity) as work:
            cls = work.classes.find(
                class_id,
                include_role=identity.role == "teacher",
                include_permissions=identity.role == "student",
            )
            if cls is None:
                raise DomainError("not_found")
            if identity.role != "teacher":
                return cls
            return {
                **cls,
                "members": work.classes.members(class_id),
                "invites": work.invites.usable(class_id, self.now()),
            }

    def teachers(self, identity: Identity, class_id: UUID) -> list[Row]:
        with self.begin(identity) as work:
            if work.classes.find(class_id) is None:
                raise DomainError("not_found")
            return work.classes.teachers(class_id)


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
    events: EventPublisher = NoopEventPublisher()

    def __call__(self, identity: Identity, class_id: UUID) -> None:
        archived = False
        with self.begin(identity) as work:
            cls = work.classes.lock(class_id)
            if cls is None:
                raise DomainError("not_found")
            _require_owner_or_admin(identity, cls)
            if cls["status"] == "archived":
                return
            work.classes.archive(class_id)
            work.audit(action="class.archive", entity="class", entity_id=class_id)
            archived = True
        if archived:
            self.events.publish(CONTROL_CHANNEL, {"type": "class_archived", "class_id": str(class_id)})


@dataclass(frozen=True)
class AddTeacher:
    begin: Begin

    def __call__(self, identity: Identity, class_id: UUID, email: str) -> Row:
        with self.begin(identity) as work:
            cls = work.classes.lock(class_id)
            if cls is None:
                raise DomainError("not_found")
            _require_owner_or_admin(identity, cls)
            if cls["status"] != "active":
                raise DomainError("class_archived")
            target = work.classes.lookup_teacher_by_email(class_id, email)
            if target is None:
                raise DomainError("teacher_not_found")
            if target["role"] != "teacher":
                raise DomainError("not_a_teacher")
            if target["status"] != "active":
                raise DomainError("teacher_inactive")
            if work.classes.teacher_role(class_id, target["id"]) is not None:
                raise DomainError("already_class_teacher")
            created_at = work.classes.add_teacher(class_id, target["id"])
            work.audit(
                action="class.add_teacher",
                entity="class",
                entity_id=class_id,
                after={"teacherId": str(target["id"]), "role": "co_teacher"},
            )
            return {
                "id": target["id"],
                "email": target["email"],
                "displayName": target["display_name"],
                "role": "co_teacher",
                "createdAt": created_at,
            }


@dataclass(frozen=True)
class RemoveTeacher:
    begin: Begin
    events: EventPublisher = NoopEventPublisher()

    def __call__(self, identity: Identity, class_id: UUID, teacher_id: UUID) -> None:
        with self.begin(identity) as work:
            cls = work.classes.lock(class_id)
            if cls is None:
                raise DomainError("not_found")
            _require_owner_or_admin(identity, cls)
            role = work.classes.teacher_role(class_id, teacher_id)
            if role is None:
                raise DomainError("not_found")
            if role == "owner":
                raise DomainError("cannot_remove_owner")
            work.classes.remove_teacher(class_id, teacher_id)
            work.audit(
                action="class.remove_teacher",
                entity="class",
                entity_id=class_id,
                after={"teacherId": str(teacher_id)},
            )
        self.events.publish(
            CONTROL_CHANNEL,
            {"type": "member_removed", "class_id": str(class_id), "user_id": str(teacher_id)},
        )


@dataclass(frozen=True)
class RemoveStudent:
    """Also from an archived class."""

    begin: Begin
    now: Clock
    events: EventPublisher = NoopEventPublisher()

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
        self.events.publish(
            CONTROL_CHANNEL,
            {"type": "member_removed", "class_id": str(class_id), "user_id": str(student_id)},
        )


@dataclass(frozen=True)
class UpdateMemberPermissions:
    begin: Begin

    def __call__(
        self, identity: Identity, class_id: UUID, student_id: UUID, permissions: list[str]
    ) -> Row:
        if not set(permissions).issubset(StudentPermission):
            raise DomainError("invalid_input")
        normalized = normalize_permissions(permissions)
        with self.begin(identity) as work:
            lock_active_class(work, class_id)
            updated = work.classes.update_member_permissions(class_id, student_id, normalized)
            if updated is None:
                raise DomainError("not_found")
            work.audit(
                action="class.update_member_permissions",
                entity="class",
                entity_id=class_id,
                after={"studentId": str(student_id), "permissions": updated},
            )
            return {"studentId": student_id, "permissions": updated}
