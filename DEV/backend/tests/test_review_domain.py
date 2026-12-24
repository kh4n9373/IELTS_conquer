"""The rules of the review, without a database."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from test_release_results import DUE_AT, facts

from npa_api.delivery.domain.release import expected_at, is_released
from npa_api.review.domain.feedback import check_question, check_wrong, shown_cause
from npa_api.review.domain.results import (
    counts_for_progress,
    explanation_state,
    lacks_explanation,
    may_ask_again,
    may_see,
    shown_status,
)
from npa_api.review.domain.stats import Graded, Item, Question, Save, build_stats
from npa_api.shared.domain.errors import DomainError

NOW = datetime(2026, 11, 22, 12, tzinfo=UTC)
HOUR = timedelta(hours=1)


def refusal(check: Callable[[], None]) -> str | None:
    try:
        check()
    except DomainError as err:
        return err.code
    return None


@pytest.mark.parametrize(
    ("status", "in_test", "code"),
    [
        ("in_progress", False, "attempt_not_final"),
        ("in_progress", True, "attempt_not_final"),
        ("submitted", False, "invalid_input"),
        ("submitted", True, None),
        ("auto_submitted", True, None),
    ],
)
def test_feedback_goes_on_a_question_of_a_finished_attempt(
    status: str, in_test: bool, code: str | None
) -> None:
    assert refusal(lambda: check_question(status=status, in_test=in_test)) == code


@pytest.mark.parametrize(
    ("correct", "code"), [(True, "question_correct"), (None, "question_correct"), (False, None)]
)
def test_a_cause_goes_on_a_wrong_question_only(correct: bool | None, code: str | None) -> None:
    assert refusal(lambda: check_wrong(correct)) == code


def test_a_cause_never_shows_on_a_right_question() -> None:
    assert (shown_cause("trap", correct=True), shown_cause("trap", correct=False)) == (None, "trap")
    assert shown_cause(None, correct=False) is None


def test_only_the_student_waits_for_the_release() -> None:
    assert not may_see("student", graded=True, released=False)
    assert may_see("student", graded=True, released=True)
    assert may_see("teacher", graded=True, released=False)
    for role in ("student", "teacher"):
        assert not may_see(role, graded=False, released=True)


def test_a_student_is_not_told_that_the_system_handed_the_attempt_in() -> None:
    assert shown_status("student", "auto_submitted") == "submitted"
    assert shown_status("teacher", "auto_submitted") == "auto_submitted"
    assert shown_status("student", "in_progress") == "in_progress"


def test_only_the_first_real_exam_attempt_counts_for_progress() -> None:
    assert counts_for_progress(number=1, mode="exam", is_trial=False)
    assert not counts_for_progress(number=2, mode="exam", is_trial=False)
    assert not counts_for_progress(number=1, mode="practice", is_trial=False)
    assert not counts_for_progress(number=1, mode="exam", is_trial=True)


def test_a_question_without_text_or_key_lacks_no_explanation() -> None:
    assert lacks_explanation(prompt="Pick one", has_key=True, explained=False)
    assert not lacks_explanation(prompt=" \n", has_key=True, explained=False)
    assert not lacks_explanation(prompt="Pick one", has_key=False, explained=False)
    assert not lacks_explanation(prompt="Pick one", has_key=True, explained=True)


def test_explanations_are_asked_for_at_most_once_an_hour() -> None:
    assert may_ask_again(None, NOW)
    assert not may_ask_again(NOW - HOUR, NOW)
    assert may_ask_again(NOW - HOUR - timedelta(microseconds=1), NOW)


def test_explanation_state() -> None:
    assert explanation_state(explained=True, lacking=False, generating=True) == "ready"
    assert explanation_state(explained=False, lacking=True, generating=True) == "pending"
    assert explanation_state(explained=False, lacking=True, generating=False) == "none"
    assert explanation_state(explained=False, lacking=False, generating=True) == "none"


def test_the_expected_time_is_the_scheduled_one_or_the_due_time() -> None:
    at = DUE_AT + HOUR
    assert expected_at(facts(policy="scheduled", release_at=at)) == at
    assert expected_at(facts(policy="after_last")) == DUE_AT


def test_a_group_of_nobody_waits_for_the_due_time() -> None:
    nobody = facts(active_recipients=0, recipients_done=0)
    assert not is_released(nobody, DUE_AT - HOUR) and is_released(nobody, DUE_AT)


def test_a_cleared_answer_takes_no_time() -> None:
    start = datetime(2026, 11, 22, 12, tzinfo=UTC)
    questions = [Question(n, "short_answer", "", [], "Passage") for n in (1, 2)]
    items = {1: Item(" ", False, ["x"]), 2: Item("x", True, ["x"])}
    saves = {n: Save(start + n * timedelta(minutes=1), False) for n in (1, 2)}
    graded = Graded("a", "A", "1", start, start, 1, 2, 50, None, items, saves)
    [student] = build_stats(questions, [graded], 600)["students"]
    assert [(a["result"], a["seconds"]) for a in student["answers"]] == [("blank", None), ("ok", 120)]
    assert student["pace"] == [[0, 0], [120, 1]]
