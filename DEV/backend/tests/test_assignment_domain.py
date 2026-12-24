"""The rules of an assignment, without a database."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from npa_api.delivery.domain.assignment import (
    Assignment,
    Settings,
    check_can_assign,
    choose_recipients,
    default_release,
    status_at,
)
from npa_api.shared.domain.errors import DomainError

OPENS = datetime(2026, 11, 22, 4, tzinfo=UTC)
DUE = OPENS + timedelta(days=1)
TICK = timedelta(microseconds=1)
SETTINGS = Settings(
    opens_at=OPENS, due_at=DUE, max_attempts=1, mode="exam", release_policy="after_submit", release_at=None
)
SCHEDULED = replace(SETTINGS, release_policy="scheduled", release_at=DUE)
ASSIGNMENT = Assignment(settings=SETTINGS, recipients=2, cancelled_at=None, started=False)


def refusal(settings: Settings, recipients: int = 1) -> str | None:
    try:
        settings.check(recipients)
    except DomainError as err:
        return err.code
    return None


@pytest.mark.parametrize(
    ("due", "code"), [(OPENS - TICK, "invalid_input"), (OPENS, "invalid_input"), (OPENS + TICK, None)]
)
def test_due_is_after_opening(due: datetime, code: str | None) -> None:
    assert refusal(replace(SETTINGS, due_at=due)) == code


def test_a_release_time_goes_with_the_scheduled_policy_only() -> None:
    assert refusal(SCHEDULED) is None
    assert refusal(replace(SCHEDULED, release_at=None)) == "invalid_input"
    assert refusal(replace(SETTINGS, release_at=DUE)) == "invalid_input"
    assert refusal(replace(SETTINGS, release_policy="after_last", release_at=DUE)) == "invalid_input"


def test_an_exam_with_more_attempts_is_not_released_after_each_one() -> None:
    twice = replace(SETTINGS, max_attempts=2)
    assert refusal(SETTINGS) is None
    assert refusal(twice) == "invalid_release"
    assert refusal(replace(twice, mode="practice")) is None
    assert refusal(replace(twice, release_policy="after_last")) is None


@pytest.mark.parametrize(
    ("attempts", "recipients", "early"),
    [(1, 1, None), (2, 1, "invalid_release"), (1, 2, "invalid_release"), (2, 2, "invalid_release")],
)
def test_an_early_release_is_for_one_attempt_of_one_student(
    attempts: int, recipients: int, early: str | None
) -> None:
    at_due = replace(SCHEDULED, max_attempts=attempts)
    assert refusal(at_due, recipients) is None
    assert refusal(replace(at_due, release_at=DUE - TICK), recipients) == early


def test_default_release() -> None:
    assert [default_release(n) for n in (1, 2, 5)] == ["after_submit", "after_last", "after_last"]


@pytest.mark.parametrize(
    ("now", "status"),
    [
        (OPENS - TICK, "upcoming"),
        (OPENS, "open"),
        (DUE - TICK, "open"),
        (DUE, "closed"),
    ],
)
def test_status_changes_exactly_at_opening_and_due(now: datetime, status: str) -> None:
    assert status_at(now, opens_at=OPENS, due_at=DUE, cancelled_at=None) == status
    assert status_at(now, opens_at=OPENS, due_at=DUE, cancelled_at=OPENS) == "cancelled"


@pytest.mark.parametrize(
    ("test_status", "class_status", "code"),
    [
        ("published", "active", None),
        ("draft", "active", "test_not_published"),
        ("archived", "active", "test_not_published"),
        ("published", "archived", "class_archived"),
        ("draft", "archived", "class_archived"),
    ],
)
def test_only_a_published_test_goes_to_an_active_class(
    test_status: str, class_status: str, code: str | None
) -> None:
    if code is None:
        check_can_assign(test_status=test_status, class_status=class_status)
        return
    with pytest.raises(DomainError, match=code):
        check_can_assign(test_status=test_status, class_status=class_status)


def test_recipients_are_the_class_or_a_part_of_it() -> None:
    a, b = uuid4(), uuid4()
    assert choose_recipients({a, b}, None) == {a, b}
    assert choose_recipients({a, b}, [b, b]) == {b}
    refused: list[tuple[set[UUID], list[UUID] | None, str]] = [
        (set(), None, "no_students"),
        ({a}, [], "no_students"),
        ({a}, [a, b], "invalid_student"),
    ]
    for members, chosen, code in refused:
        with pytest.raises(DomainError, match=code):
            choose_recipients(members, chosen)


@pytest.mark.parametrize(
    ("state", "code"),
    [
        ({"started": True}, "assignment_started"),
        ({"cancelled_at": OPENS}, "assignment_cancelled"),
        ({"started": True, "cancelled_at": OPENS}, "assignment_cancelled"),
    ],
)
def test_a_started_or_cancelled_assignment_is_locked(state: dict[str, Any], code: str) -> None:
    locked = replace(ASSIGNMENT, **state)
    with pytest.raises(DomainError, match=code):
        locked.require_editable()
    # The lock is checked before the new settings are.
    with pytest.raises(DomainError, match=code):
        locked.changed({"due_at": OPENS})


def test_a_change_keeps_the_rest_and_is_checked_for_all_recipients() -> None:
    assert ASSIGNMENT.changed({"mode": "practice"}) == replace(SETTINGS, mode="practice")
    with pytest.raises(DomainError, match="invalid_release"):
        ASSIGNMENT.changed({"release_policy": "scheduled", "release_at": DUE - TICK})


def test_leaving_the_scheduled_policy_drops_its_time() -> None:
    scheduled = replace(ASSIGNMENT, settings=SCHEDULED)
    assert scheduled.changed({"mode": "practice"}).release_at == DUE
    assert scheduled.changed({"release_policy": "after_last"}).release_at is None
    with pytest.raises(DomainError, match="invalid_input"):
        scheduled.changed({"release_policy": "after_last", "release_at": DUE})
