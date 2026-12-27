"""The rules of a test and its key, without a database."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from npa_api.authoring.application.structure import RangeBody
from npa_api.authoring.domain import test as rules
from npa_api.authoring.domain.answer_key import (
    AnswerKey,
    StoredAnswer,
    changed_answers,
    require_as_seen,
    require_questions,
    split_sent,
)
from npa_api.authoring.domain.asset import MAX_BYTES, Asset, OcrJob, accepts, require_size, starts_ocr
from npa_api.authoring.domain.key_import import KeyDraft, decide
from npa_api.authoring.domain.readiness import readiness
from npa_api.authoring.domain.structure import changed_questions, ranges_of, require_room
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


@pytest.mark.parametrize(
    ("status", "code"), [("draft", None), ("published", None), ("archived", "test_locked")]
)
def test_only_an_archived_test_is_closed_for_another_reading(status: Any, code: str | None) -> None:
    test = rules.Test(id=uuid4(), teacher_id=uuid4(), authoring="pdf", status=status)
    assert code_of(test.require_not_archived) == code


def test_questions_are_imported_into_a_typed_test_with_an_open_key() -> None:
    def test(authoring: Any) -> rules.Test:
        return rules.Test(id=uuid4(), teacher_id=uuid4(), authoring=authoring, status="draft")

    assert code_of(test("manual").require_manual) is None
    assert code_of(test("pdf").require_manual) == "not_manual"
    assert code_of(AnswerKey(uuid4(), 1, None).require_unapproved) is None
    assert code_of(AnswerKey(uuid4(), 1, datetime.now(UTC)).require_unapproved) == "test_locked"
    assert code_of(lambda: require_room(95, 5)) is None
    assert code_of(lambda: require_room(95, 6)) == "too_many_questions"


@pytest.mark.parametrize(
    ("kind", "media_type", "accepted"),
    [
        ("student_pdf", "application/pdf", True),
        ("student_pdf", "image/png", False),
        ("key_source", "application/pdf", True),
        ("key_source", "image/png", True),
        ("key_source", "image/jpeg", True),
        ("key_source", "image/gif", False),
        ("key_source", "", False),
    ],
)
def test_which_files_are_accepted(kind: Any, media_type: str, accepted: bool) -> None:
    assert accepts(kind, media_type) is accepted


def test_a_file_holds_30_mb() -> None:
    assert MAX_BYTES == 31_457_280
    assert code_of(lambda: require_size(MAX_BYTES)) is None
    assert code_of(lambda: require_size(MAX_BYTES + 1)) == "file_too_large"


def test_only_a_student_pdf_sent_with_process_goes_to_ocr() -> None:
    assert starts_ocr("student_pdf", True)
    assert not starts_ocr("student_pdf", False)
    assert not starts_ocr("key_source", True)


def test_a_link_is_refused_for_a_replaced_file() -> None:
    asset = Asset(uuid4(), "key", None)
    assert code_of(lambda: asset.require_revision(None)) is None
    assert code_of(lambda: asset.require_revision(asset.id)) is None
    assert code_of(lambda: asset.require_revision(uuid4())) == "key_source_changed"


def test_only_a_failed_reading_of_an_approved_file_is_retried() -> None:
    assert code_of(Asset(uuid4(), "key", datetime.now(UTC)).require_ocr_approved) is None
    assert code_of(Asset(uuid4(), "key", None).require_ocr_approved) == "ocr_not_retryable"
    for state in ("queued", "running", "done", "failed"):
        code = None if state == "failed" else "ocr_not_retryable"
        assert code_of(OcrJob(uuid4(), state).require_failed) == code  # type: ignore[arg-type]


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
    letter = [item(1, answers=["A"])]
    assert reasons(questions=[choice], items=letter, authoring="manual") == ["incomplete_question"]
    assert reasons(questions=[choice], items=letter) == []  # a PDF shows its own options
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


# ---- the draft answer key ----


@pytest.mark.parametrize(
    ("has_text_layer", "as_import", "as_scan"),
    [
        (True, None, "key_has_text_layer"),
        (False, "key_no_text_layer", None),
        (None, "key_no_text_layer", "key_has_text_layer"),
    ],
)
def test_a_file_is_imported_or_scanned_and_an_unknown_one_neither(
    has_text_layer: bool | None, as_import: str | None, as_scan: str | None
) -> None:
    file = Asset(uuid4(), "key", None, has_text_layer)
    assert code_of(file.require_text_layer) == as_import
    assert code_of(file.require_no_text_layer) == as_scan


def test_an_answer_belongs_to_a_question_of_the_test() -> None:
    assert code_of(lambda: require_questions({1: ["A"], 2: ["B"]}, {1, 2, 3})) is None
    assert code_of(lambda: require_questions({1: ["A"], 4: ["B"]}, {1, 2, 3})) == "invalid_input"


@pytest.mark.parametrize(
    ("seen", "code"),
    [
        ({1: ["Moss", "fern"]}, None),
        ({1: ["Moss", "fern"], 2: ["ash"]}, None),
        ({1: ["fern", "Moss"], 2: ["ash"]}, "key_changed"),
        ({1: ["moss", "fern"]}, "key_changed"),
        ({1: ["Moss"]}, "key_changed"),
        ({1: ["changed"], 3: ["ash"]}, "invalid_input"),
    ],
)
def test_a_review_holds_only_for_the_answers_seen(seen: dict[int, list[str]], code: str | None) -> None:
    stored = {1: StoredAnswer(["Moss", "fern"], "scan", False), 2: StoredAnswer(["ash"], "manual", True)}
    assert code_of(lambda: require_as_seen(stored, seen)) == code


def stored(answers: list[str], origin: Any = "scan", *, reviewed: bool = False) -> StoredAnswer:
    return StoredAnswer(answers, origin, reviewed)


@pytest.mark.parametrize(
    ("draft", "held", "decision"),
    [
        (KeyDraft(9, ["A"], False, 1, None), None, "unmatched"),
        (KeyDraft(1, ["moss"], False, 1, None), None, "fill"),
        (KeyDraft(1, ["moss"], False, 1, None), stored(["fern"]), "fill"),
        (KeyDraft(1, ["moss"], False, 1, None), stored(["fern"], "import"), "fill"),
        (KeyDraft(1, ["moss"], True, 1, None), None, "fill_flagged"),
        (KeyDraft(1, ["one two three"], False, 1, None), None, "fill_flagged"),
        (KeyDraft(2, ["moss"], False, 1, None), None, "fill_flagged"),
        (KeyDraft(1, ["moss"], False, 1, None, frozenset({1, 2})), None, "fill"),
        (KeyDraft(1, ["moss"], False, 1, None, frozenset({1, 9})), None, "fill_flagged"),
        (KeyDraft(1, [], True, 1, None), None, "empty"),
        (KeyDraft(1, [], True, 1, None), stored(["fern"]), "empty"),
        (KeyDraft(1, ["moss"], False, 1, None), stored(["fern"], "manual"), "keep"),
        (KeyDraft(1, [], True, 1, None), stored(["fern"], "manual"), "keep"),
        (KeyDraft(1, ["moss"], True, 1, None), stored(["moss"], reviewed=True), "keep"),
        (KeyDraft(1, ["Moss"], False, 1, None), stored(["moss"], reviewed=True), "conflict"),
        (KeyDraft(1, ["moss"], False, 1, None), stored(["fern"], "manual", reviewed=True), "conflict"),
        (KeyDraft(1, [], True, 1, None), stored(["fern"], reviewed=True), "conflict"),
    ],
)
def test_what_a_file_changes_in_the_key(draft: KeyDraft, held: StoredAnswer | None, decision: str) -> None:
    questions: dict[int, Shape] = {1: ("short_answer", 2, []), 2: ("tfng", None, [])}
    assert decide(draft, questions, held) == decision


@pytest.mark.parametrize(
    ("status", "code"), [("draft", "test_not_published"), ("published", None), ("archived", None)]
)
def test_a_key_is_corrected_once_its_test_was_published(status: Any, code: str | None) -> None:
    assert code_of(rules.Test(uuid4(), uuid4(), "manual", status).require_correctable) == code


def test_a_correction_starts_from_the_version_the_teacher_saw() -> None:
    key = AnswerKey(uuid4(), 2, datetime.now(UTC))
    assert code_of(lambda: key.require_version(2)) is None
    assert [code_of(lambda n=n: key.require_version(n)) for n in (1, 3)] == ["key_changed"] * 2


@pytest.mark.parametrize(
    ("sent", "changed"),
    [
        ({1: ["moss", "fern"], 2: ["oak"]}, [2]),
        ({1: ["fern", "moss"]}, [1]),  # another order
        ({1: ["Moss", "fern"]}, [1]),
        ({1: ["moss"]}, [1]),
        ({3: ["elm"], 2: ["ash"]}, [3]),  # nothing was stored
        ({1: ["moss", "fern"], 2: ["ash"]}, []),
    ],
)
def test_which_answers_a_correction_really_changes(sent: dict[int, list[str]], changed: list[int]) -> None:
    stored = {1: StoredAnswer(["moss", "fern"], "scan", True), 2: StoredAnswer(["ash"], "manual", True)}
    if changed:
        assert changed_answers(stored, sent) == {n: sent[n] for n in changed}
    else:
        assert code_of(lambda: changed_answers(stored, sent)) == "key_unchanged"
