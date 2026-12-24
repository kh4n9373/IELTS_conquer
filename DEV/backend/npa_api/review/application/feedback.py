"""A teacher writes comments and causes. Ownership comes first: settling must not reveal anything to
strangers. Then an overdue attempt is settled, in a transaction of its own, and then the action runs."""

from dataclasses import dataclass
from datetime import UTC
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.feedback import Cause, check_question, check_wrong
from .ports import BeginTeacher, Row, SettleIfDue, TeacherAttempts


def _settle_own(
    begin: BeginTeacher, settle_if_due: SettleIfDue, identity: Identity, attempt_id: UUID
) -> None:
    with begin(identity) as attempts:
        if not attempts.exists(attempt_id):
            raise DomainError("not_found")
    settle_if_due(attempt_id)


def _require_question(attempts: TeacherAttempts, attempt_id: UUID, number: int) -> None:
    found = attempts.question(attempt_id, number)
    if found is None:
        raise DomainError("not_found")
    status, in_test = found
    check_question(status=status, in_test=in_test)


@dataclass(frozen=True)
class SaveComment:
    begin: BeginTeacher
    now: Clock
    settle_if_due: SettleIfDue

    def __call__(self, identity: Identity, attempt_id: UUID, number: int, text: str) -> Row:
        _settle_own(self.begin, self.settle_if_due, identity, attempt_id)
        now = self.now()
        with self.begin(identity) as attempts:
            _require_question(attempts, attempt_id, number)
            attempts.save_comment(attempt_id, number, text, now)
        return {"number": number, "comment": text, "updatedAt": now.astimezone(UTC).isoformat()}


@dataclass(frozen=True)
class DeleteComment:
    begin: BeginTeacher
    settle_if_due: SettleIfDue

    def __call__(self, identity: Identity, attempt_id: UUID, number: int) -> None:
        _settle_own(self.begin, self.settle_if_due, identity, attempt_id)
        with self.begin(identity) as attempts:
            _require_question(attempts, attempt_id, number)
            attempts.delete_comment(attempt_id, number)


@dataclass(frozen=True)
class SaveCause:
    begin: BeginTeacher
    now: Clock
    settle_if_due: SettleIfDue

    def __call__(self, identity: Identity, attempt_id: UUID, number: int, cause: Cause) -> Row:
        _settle_own(self.begin, self.settle_if_due, identity, attempt_id)
        with self.begin(identity) as attempts:
            _require_question(attempts, attempt_id, number)
            check_wrong(attempts.correct(attempt_id, number))
            attempts.save_cause(attempt_id, number, cause, self.now())
        return {"number": number, "cause": cause}


@dataclass(frozen=True)
class DeleteCause:
    begin: BeginTeacher
    settle_if_due: SettleIfDue

    def __call__(self, identity: Identity, attempt_id: UUID, number: int) -> None:
        _settle_own(self.begin, self.settle_if_due, identity, attempt_id)
        with self.begin(identity) as attempts:
            _require_question(attempts, attempt_id, number)
            check_wrong(attempts.correct(attempt_id, number))
            attempts.delete_cause(attempt_id, number)
