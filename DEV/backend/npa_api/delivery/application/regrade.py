"""Grades finished attempts again after a key correction (Chấm lại)."""

from datetime import datetime
from uuid import UUID

from ...grading.domain.run import grade_attempt
from ..domain.attempt import grace_cutoff
from ..domain.release import is_released
from .ports import RegradeStore


def regrade_test(store: RegradeStore, test_id: UUID, version_id: UUID, now: datetime) -> tuple[int, int]:
    """Adds one run per finished attempt of the test. Returns (attempts graded, scores changed).

    The caller holds the test row for update and has approved `version_id`. Open attempts are neither
    read nor locked: they wait for that row and are graded with the new key when handed in.
    """
    sheets = store.finished(test_id, version_id)
    facts = store.release_facts([attempt_id for attempt_id, _ in sheets], grace_cutoff(now))
    changed = 0
    for attempt_id, sheet in sheets:
        released = is_released(facts[attempt_id], now)
        changed += store.store(attempt_id, sheet, grade_attempt(sheet), released=released)
    return len(sheets), changed
