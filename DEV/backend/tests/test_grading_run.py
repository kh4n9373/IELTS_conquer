"""One attempt graded from the row the database gives to the row it stores. No database."""

import json
from typing import Any

import pytest

from npa_api.delivery.infrastructure import settling as settle
from npa_api.grading.domain.run import grade_attempt


def graded(data: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    sheet = settle.sheet_of(data)
    run, items = settle.run_json(sheet, grade_attempt(sheet))
    return json.loads(run), json.loads(items)


def question(
    number: int, *accepted: str, group: int | None = None, limit: int | None = None
) -> dict[str, Any]:
    return {
        "number": number,
        "type": "short_answer",
        "wordLimit": limit,
        "group": group,
        "accepted": list(accepted),
        "options": [],
    }


def row(questions: list[dict[str, Any]], answers: dict[int, str | None], **over: Any) -> dict[str, Any]:
    return {
        "keyVersionId": "key-1",
        "rules": "standard-1",
        "testType": "ielts_standard",
        "questions": questions,
        "answers": [{"number": n, "value": v} for n, v in answers.items()],
        **over,
    }


def forty(right: int, **over: Any) -> dict[str, Any]:
    return row([question(n, "yes") for n in range(1, 41)], dict.fromkeys(range(1, right + 1), "yes"), **over)


def test_everything_that_is_stored() -> None:
    questions = [question(1, "river", "stream"), question(2, "lake", limit=1), question(3, "sea")]
    run, items = graded(row(questions, {1: " River. ", 2: "big lake", 3: None}, testType="course"))
    assert run == {
        "keyVersionId": "key-1",
        "rulesVersion": "standard-1",
        "testType": "course",
        "correct": 1,
        "total": 3,
        "percent": 33.33,
        "band": None,
        "bandTableVersion": None,
    }
    assert items == [
        {
            "number": 1,
            "given": " River. ",
            "correct": True,
            "reason": "correct",
            "accepted": ["river", "stream"],
        },
        {
            "number": 2,
            "given": "big lake",
            "correct": False,
            "reason": "over_word_limit",
            "accepted": ["lake"],
        },
        {"number": 3, "given": None, "correct": False, "reason": "blank", "accepted": ["sea"]},
    ]


def test_the_rule_set_of_the_test_is_used_and_stored() -> None:
    for rules, right in (("standard-1", 0), ("pilot-1", 1)):
        run, _ = graded(row([question(1, "river")], {1: "the river"}, rules=rules))
        assert (run["rulesVersion"], run["correct"]) == (rules, right)


def test_ielts_band_comes_with_its_table_version() -> None:
    run, _ = graded(forty(30))
    assert (run["correct"], run["total"], run["percent"]) == (30, 40, 75.0)
    assert (run["band"], run["bandTableVersion"]) == ("7.0", "academic-reading-2026-1")


@pytest.mark.parametrize("right", range(41))
def test_a_course_test_never_has_a_band(right: int) -> None:
    run, _ = graded(forty(right, testType="course"))
    assert (run["correct"], run["band"], run["bandTableVersion"]) == (right, None, None)


def test_a_test_without_an_approved_key_is_not_graded() -> None:
    with pytest.raises(RuntimeError, match="^no approved key$"):
        graded(forty(40, keyVersionId=None))


def test_a_test_without_questions_is_zero_percent() -> None:
    run, items = graded(row([], {}))
    assert (run["correct"], run["total"], run["percent"], items) == (0, 0, 0, [])


def reasons(questions: list[dict[str, Any]], answers: dict[int, str | None]) -> list[str]:
    return [i["reason"] for i in graded(row(questions, answers))[1]]


def test_a_blank_in_an_answer_group_is_blank() -> None:
    both = [question(1, "a", group=1), question(2, "c", group=1)]
    assert reasons(both, {1: "c", 2: " "}) == ["correct", "blank"]


def test_answers_in_a_group_move_over_to_score_as_many_as_possible() -> None:
    # "a" fits both slots and "b" only the first, so "a" gives way.
    assert reasons([question(1, "a", "b", group=1), question(2, "a", group=1)], {1: "a", 2: "b"}) == [
        "correct",
        "correct",
    ]
    # Both fit only the first slot: the earlier answer keeps it.
    assert reasons([question(1, "a", "b", group=1), question(2, "c", group=1)], {1: "a", 2: "b"}) == [
        "correct",
        "wrong",
    ]
