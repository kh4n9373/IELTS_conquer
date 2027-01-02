"""What a student does in the exam room. Settling is always a transaction of its own, before the action:
when grading fails, the action still goes on and no answer is lost."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ...shared.infrastructure.events import CONTROL_CHANNEL, EventPublisher, NoopEventPublisher
from ..domain.attempt import check_writer
from .ports import Answer, BeginAttempt, Row, SignUrl
from .settling import SettleAttempts

PDF_URL_SECONDS = 300


@dataclass(frozen=True)
class StartAttempt:
    begin: BeginAttempt
    now: Clock
    events: EventPublisher = NoopEventPublisher()

    def __call__(self, identity: Identity, assignment_id: UUID, device: str) -> UUID:
        with self.begin(identity) as attempts:
            attempt_id, mode = attempts.start(assignment_id, self.now(), device)
        if mode == "exam":
            self.events.publish(
                CONTROL_CHANNEL,
                {"type": "exam_started", "user_id": str(identity.user_id), "attempt_id": str(attempt_id)},
            )
        return attempt_id


@dataclass(frozen=True)
class ClaimAttempt:
    begin: BeginAttempt
    now: Clock
    settling: SettleAttempts

    def __call__(self, identity: Identity, attempt_id: UUID) -> str:
        self.settling.settle_if_due(attempt_id)
        with self.begin(identity) as attempts:
            return attempts.claim(attempt_id, self.now())


@dataclass(frozen=True)
class SaveAnswers:
    begin: BeginAttempt
    now: Clock
    settling: SettleAttempts

    def __call__(self, identity: Identity, attempt_id: UUID, token: str, answers: Sequence[Answer]) -> Row:
        self.settling.settle_if_due(attempt_id)
        now = self.now()
        with self.begin(identity) as attempts:
            result = attempts.save(attempt_id, token, answers, now)
        if result["status"] == "superseded":
            raise DomainError("stale_device")
        late = result["late"] > 0  # the time decides, so it is all of them or none
        return {
            "accepted": [] if late else [{"number": a.number, "seq": a.seq} for a in answers],
            "late": [a.number for a in answers] if late else [],
            "serverNow": now,
        }


@dataclass(frozen=True)
class SubmitAttempt:
    begin: BeginAttempt
    settling: SettleAttempts

    def __call__(self, identity: Identity, attempt_id: UUID, token: str) -> Row:
        with self.begin(identity) as attempts:
            held = attempts.writer_token(attempt_id)
        check_writer(held, token)
        self.settling.settle_if_due(attempt_id)  # too late to count as handed in by the student
        self.settling.settle(attempt_id, source="student")  # a grading failure here is the student's to see
        with self.begin(identity) as attempts:
            return attempts.outcome(attempt_id)


@dataclass(frozen=True)
class AttemptQueries:
    begin: BeginAttempt
    now: Clock
    settling: SettleAttempts
    sign_url: SignUrl | None  # None: no file storage is set up

    def room(self, identity: Identity, attempt_id: UUID) -> Row:
        self.settling.settle_if_due(attempt_id)
        with self.begin(identity) as attempts:
            return attempts.room(attempt_id, self.now())

    def pdf_url(self, identity: Identity, attempt_id: UUID) -> Row:
        with self.begin(identity) as attempts:
            key = attempts.pdf_key(attempt_id, self.now())
        if self.sign_url is None:
            raise DomainError("storage_unavailable")
        try:
            url = self.sign_url(key, PDF_URL_SECONDS)
        except Exception:
            raise DomainError("storage_unavailable") from None
        return {"url": url, "expiresIn": PDF_URL_SECONDS}
