"""The rules of a test and its key, without a database."""

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest

from npa_api.authoring.application.structure import RangeBody
from npa_api.authoring.domain import test as rules
from npa_api.authoring.domain.answer_key import split_sent
from npa_api.authoring.domain.readiness import readiness
from npa_api.authoring.domain.structure import changed_questions, ranges_of
from npa_api.shared.domain.errors import DomainError

Shape = tuple[str, int | None, list[str]]


def code_of(check: Callable[[], object]) -> str | None:
    try:
        check()
    except DomainError as err:
        return err.code
    return None


@pytest.mark.parametrize(
    ("status", "as_draft", "as_published"),
    [
        ("draft", None, "test_not_published"),
        ("published", "test_locked", None),
        ("archived", "test_locked", "test_not_published"),
    ],
)
def test_only_a_draft_changes_and_only_a_published_test_is_archived(
    status: Any, as_draft: str | None, as_published: str | None
) -> None:
    test = rules.Test(id=uuid4(), teacher_id=uuid4(), authoring="pdf", status=status)
    assert code_of(test.require_draft) == as_draft
    assert code_of(test.require_published) == as_published


CHOICE: Shape = ("multiple_choice", None, ["red", "blue"])


@pytest.mark.parametrize(
    ("new", "changed"),
    [
        ({1: CHOICE}, []),  # the same, whatever happened to its prompt
        ({1: ("tfng", None, ["red", "blue"])}, [1]),
        ({1: ("multiple_choice", 2, ["red", "blue"])}, [1]),
        ({1: ("multiple_choice", None, ["blue", "red"])}, [1]),
        ({1: ("multiple_choice", None, ["red", "blue", "green"])}, [1]),
        ({}, []),  # gone: its answer is deleted, not checked again
        ({1: CHOICE, 2: CHOICE}, []),  # 2 is new: there is no review to lose
    ],
)
def test_which_questions_need_their_answer_checked_again(new: dict[int, Shape], changed: list[int]) -> None:
    assert changed_questions({1: CHOICE}, new) == changed


def test_answers_sent_beside_their_questions() -> None:
    assert split_sent({1: ["A"], 2: [], 3: None}) == ({1: ["A"]}, [2])
    assert split_sent({3: None}) == ({}, [])


def test_ranges_join_neighbours_of_the_same_kind() -> None:
    def q(number: int, kind: str = "tfng", limit: int | None = None, group: int | None = None) -> Any:
        return {"number": number, "questionType": kind, "wordLimit": limit, "answerGroup": group}

    questions = [q(1), q(2), q(4), q(5, "ynng"), q(6, "ynng", 2), q(7, "ynng", 2, 7), q(8, "ynng", 2, 7)]
    assert [(r["from"], r["to"]) for r in ranges_of(questions)] == [(1, 2), (4, 4), (5, 5), (6, 6), (7, 8)]
    assert ranges_of([]) == []


def test_a_range_may_not_run_backwards() -> None:
    with pytest.raises(ValueError, match="invalid range"):
        RangeBody.model_validate({"from": 3, "to": 2, "questionType": "tfng"})


def question(number: int, **extra: Any) -> dict[str, Any]:
    return {"number": number, "question_type": "tfng", "prompt": "p", "options": []} | extra


def item(number: int, **extra: Any) -> dict[str, Any]:
    return {"question_number": number, "answers": ["TRUE"], "flagged": False, "reviewed_at": "x"} | extra


def reasons(
    *,
    pdf: bool = True,
    sections: list[Any] | None = None,
    questions: list[Any] | None = None,
    items: list[Any] | None = None,
    **test: Any,
) -> list[str]:
    """A ready PDF test, except for what is passed."""
    return readiness(
        {"test_type": "course", "duration_minutes": 30, "authoring": "pdf"} | test,
        [{"kind": "student_pdf", "page_count": 3}] if pdf else [{"kind": "key_source", "page_count": 3}],
        [{"passage_pages": [1], "question_pages": [3]}] if sections is None else sections,
        [question(1)] if questions is None else questions,
        [item(1)] if items is None else items,
    )


def test_each_reason_that_blocks_publishing() -> None:
    assert reasons() == []
    assert reasons(pdf=False) == ["missing_pdf"]
    assert reasons(pdf=False, authoring="manual") == []
    assert reasons(sections=[], questions=[], items=[]) == ["no_sections"]
    choice = question(1, question_type="multiple_choice", options=["only"])
    assert reasons(questions=[choice], authoring="manual") == ["incomplete_question"]
    assert reasons(questions=[choice]) == []  # a PDF shows its own options
    assert reasons(questions=[question(1, prompt="")], authoring="manual") == ["incomplete_question"]
    for page in (0, 4):
        assert reasons(sections=[{"passage_pages": [page], "question_pages": []}]) == ["page_out_of_range"]
    assert reasons(questions=[]) == ["question_gap"]
    assert reasons(questions=[question(2)], items=[item(2)]) == ["question_gap"]
    assert reasons(questions=[question(1, question_type=None)]) == ["missing_type"]
    assert reasons(items=[]) == reasons(items=[item(1, answers=[])]) == ["missing_answer"]
    assert reasons(items=[item(1, flagged=True)]) == ["unreviewed_answer"]
    assert reasons(items=[item(1, reviewed_at=None)]) == ["unreviewed_answer"]
    assert reasons(test_type="ielts_standard") == ["ielts_shape"]


def test_an_ielts_test_has_3_sections_40_questions_and_60_minutes() -> None:
    page = {"passage_pages": [1], "question_pages": [2]}
    numbers = range(1, 41)

    def ielts(sections: int = 3, questions: int = 40, minutes: int = 60) -> list[str]:
        return reasons(
            test_type="ielts_standard",
            duration_minutes=minutes,
            sections=[page] * sections,
            questions=[question(n) for n in numbers[:questions]],
            items=[item(n) for n in numbers[:questions]],
        )

    assert ielts() == []
    assert ielts(sections=4) == ielts(questions=39) == ielts(minutes=61) == ["ielts_shape"]


def test_reasons_keep_their_order_and_appear_once() -> None:
    bad = [question(2, question_type=None), question(3), question(4), question(5)]
    items = [item(4, flagged=True), item(5, flagged=True)]
    out = [{"passage_pages": [9, 9], "question_pages": [9]}]
    assert reasons(sections=out, questions=bad, items=items, test_type="ielts_standard") == [
        "page_out_of_range",
        "question_gap",
        "missing_type",
        "missing_answer",
        "unreviewed_answer",
        "ielts_shape",
    ]
    assert reasons(pdf=False, sections=[], test_type="ielts_standard") == [
        "missing_pdf",
        "no_sections",
        "ielts_shape",
    ]
