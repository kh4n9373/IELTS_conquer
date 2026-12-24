"""Settles an attempt: locks it, grades it and stores the result in one transaction."""

import logging
from dataclasses import dataclass
from uuid import UUID

from ...grading.domain.run import grade_attempt
from ...shared.domain.clock import Clock
from ..domain.attempt import FinishedBy, grace_cutoff
from .ports import BeginSettling

log = logging.getLogger("npa.grading")


@dataclass(frozen=True)
class SettleAttempts:
    begin: BeginSettling
    now: Clock

    def settle(self, attempt_id: UUID, *, source: FinishedBy, asked_by: UUID | None = None) -> bool:
        """True when this call settled the attempt. An already settled attempt is left alone.

        `asked_by`: the student, when nobody has checked yet that the attempt is theirs.
        """
        now = self.now()
        with self.begin() as work:
            attempt = work.lock(attempt_id)
            if attempt is None or not attempt.may_finish(now, source):
                return False
            if asked_by is not None and asked_by != attempt.student_id:
                return False
            work.store(attempt_id, source, now, attempt.sheet, grade_attempt(attempt.sheet))
        return True

    def settle_if_due(self, attempt_id: UUID, asked_by: UUID | None = None) -> None:
        """Request-time check, so an attempt settles even when no sweep ran. Never fails the request."""
        try:
            self.settle(attempt_id, source="auto", asked_by=asked_by)
        except Exception as err:
            # Only the id and the error class: exception text may contain answers.
            log.error("settle failed attempt=%s error=%s", attempt_id, type(err).__name__)

    def sweep(self, limit: int = 50) -> int:
        """Settles what is due, each in its own transaction: one failure does not stop the others."""
        cutoff = grace_cutoff(self.now())
        with self.begin() as work:
            due = work.due(cutoff, limit)
        settled = 0
        for attempt_id in due:
            try:
                settled += self.settle(attempt_id, source="auto")
            except Exception as err:
                log.error("sweep failed attempt=%s error=%s", attempt_id, type(err).__name__)
        return settled
