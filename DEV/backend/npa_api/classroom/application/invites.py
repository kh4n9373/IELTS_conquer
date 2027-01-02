"""Codes that let students into a class."""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from ...identity.domain.account import check_student
from ...identity.domain.passwords import hash_password
from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.invite_code import new_invite_code
from .classes import lock_active_class
from .ports import Begin, BeginSystem, NewStudent, Row, Work


def _require_student_invite_access(work: Work, class_id: UUID) -> Row:
    cls = work.classes.find_for_invite(class_id)
    if cls is None:
        raise DomainError("not_found")
    if not cls["can_invite"]:
        raise DomainError("forbidden")
    if cls["status"] != "active":
        raise DomainError("class_archived")
    if cls["owner_status"] == "locked":
        raise DomainError("forbidden")
    return cls


@dataclass(frozen=True)
class ListInvites:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, class_id: UUID) -> list[Row]:
        with self.begin(identity) as work:
            if identity.role == "student":
                _require_student_invite_access(work, class_id)
            elif work.classes.find(class_id) is None:
                raise DomainError("not_found")
            return work.invites.usable(class_id, self.now())


@dataclass(frozen=True)
class CreateInvite:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, class_id: UUID, days: int) -> Row:
        expires_at = self.now() + timedelta(days=days)
        with self.begin(identity) as work:
            if identity.role == "student":
                cls = _require_student_invite_access(work, class_id)
            else:
                cls = lock_active_class(work, class_id)
            invite = work.invites.create(class_id, cls["teacher_id"], new_invite_code(), expires_at)
            # Never the code: whoever reads it can enter the class.
            work.audit(
                action="invite.create",
                entity="invite",
                entity_id=invite["id"],
                after={"classId": str(class_id)},
            )
            return invite


@dataclass(frozen=True)
class DisableInvite:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, invite_id: UUID) -> None:
        with self.begin(identity) as work:
            invite = work.invites.lock(invite_id)
            if invite is None:
                raise DomainError("not_found")
            if invite["disabled_at"] is not None:
                return
            work.invites.disable(invite_id, self.now())
            work.audit(action="invite.disable", entity="invite", entity_id=invite_id)


@dataclass(frozen=True)
class PreviewInvite:
    begin: BeginSystem
    now: Clock

    def __call__(self, code: str) -> str:
        """The class name, and nothing else: anyone may ask."""
        with self.begin() as admissions:
            class_name = admissions.class_name(code, self.now())
        if class_name is None:
            raise DomainError("not_found")
        return class_name


@dataclass(frozen=True)
class RegisterStudent:
    begin: BeginSystem
    now: Clock

    def __call__(
        self,
        code: str,
        *,
        email: str,
        password: str,
        display_name: str,
        age_group: str,
        core_learning: bool,
        ai_processing: bool,
    ) -> UUID:
        check_student(age_group=age_group, core_learning=core_learning)
        student = NewStudent(email, hash_password(password), display_name, ai_processing)
        with self.begin() as admissions:
            return admissions.register(code, student, self.now())


@dataclass(frozen=True)
class JoinClass:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, code: str) -> None:
        with self.begin(identity) as work:
            work.invites.join(code, self.now())
