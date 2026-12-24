"""Attempt rules, without a database."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from npa_api.delivery.domain.attempt import OpenAttempt, check_writer, grace_cutoff
from npa_api.grading.domain.run import AnswerSheet
from npa_api.shared.domain.errors import DomainError

DEADLINE = datetime(2026, 11, 22, 6, tzinfo=UTC)
SHEET = AnswerSheet(key_version_id=None, rules="standard-1", test_type="course", questions=[], answers={})


@pytest.mark.parametrize(
    ("after", "over"),
    [
        (timedelta(0), False),
        (timedelta(seconds=30), False),
        (timedelta(seconds=30, microseconds=1), True),
    ],
)
def test_the_system_waits_for_the_whole_grace_period(after: timedelta, over: bool) -> None:
    now = DEADLINE + after
    assert (DEADLINE < grace_cutoff(now)) is over
    attempt = OpenAttempt(student_id=uuid4(), deadline_at=DEADLINE, sheet=SHEET)
    assert attempt.may_finish(now, "auto") is over
    assert attempt.may_finish(now, "student")


def test_the_student_may_hand_in_early() -> None:
    attempt = OpenAttempt(student_id=uuid4(), deadline_at=DEADLINE, sheet=SHEET)
    assert attempt.may_finish(DEADLINE - timedelta(hours=1), "student")


def test_only_the_latest_token_may_write() -> None:
    check_writer("token", "token")
    for held in ("newer", None):
        with pytest.raises(DomainError, match="^stale_device$"):
            check_writer(held, "token")
