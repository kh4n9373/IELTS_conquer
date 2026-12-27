"""An admin creates, locks and approves teachers."""

import secrets
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.account import check_pending
from ..domain.passwords import hash_password
from .ports import Begin, Row, Work
from .sign_in import SendPasswordLink

ACTIVATION_TTL = timedelta(hours=72)


@dataclass(frozen=True)
class TeacherQueries:
    begin: Begin

    def all(self, identity: Identity) -> list[Row]:
        with self.begin(identity) as work:
            return work.teachers.all()


@dataclass(frozen=True)
class CreateTeacher:
    begin: Begin
    send_password_link: SendPasswordLink

    def __call__(self, identity: Identity, email: str, display_name: str) -> Row:
        # Unusable until the teacher sets a password through the emailed link.
        placeholder = hash_password(secrets.token_hex(32))
        with self.begin(identity) as work:
            created = work.teachers.create(email, placeholder, display_name)
            work.audit(action="teacher.create", entity="user", entity_id=created, after={"email": email})
        try:
            sent = self.send_password_link(email, ACTIVATION_TTL, "Kích hoạt tài khoản giáo viên")
        except DomainError:  # no mail provider; the teacher exists and can sign in with Google
            sent = False
        return {
            "id": created,
            "email": email,
            "displayName": display_name,
            "status": "active",
            "activationSent": sent,
        }


def _lock_status(work: Work, teacher_id: UUID) -> str:
    status = work.teachers.lock_status(teacher_id)
    if status is None:
        raise DomainError("not_found")
    return status


@dataclass(frozen=True)
class SetTeacherStatus:
    begin: Begin
    verb: str  # names the action in the audit log
    status: str

    def __call__(self, identity: Identity, teacher_id: UUID) -> None:
        with self.begin(identity) as work:
            before = _lock_status(work, teacher_id)
            if before == self.status:
                return
            work.teachers.set_status(teacher_id, self.status)
            work.audit(
                action=f"teacher.{self.verb}",
                entity="user",
                entity_id=teacher_id,
                before={"status": before},
                after={"status": self.status},
            )


@dataclass(frozen=True)
class ApproveTeacher:
    """Activates a teacher who signed up with Google. Rejecting one is a lock."""

    begin: Begin
    activate: SetTeacherStatus

    def __call__(self, identity: Identity, teacher_id: UUID) -> None:
        # Two transactions: a lock in between is overwritten (#107).
        with self.begin(identity) as work:
            check_pending(_lock_status(work, teacher_id))
        self.activate(identity, teacher_id)
