"""What the live test (tests/live) accepts from a real AI. Needs no provider."""

import pytest
from live.test_review_chat_live import (
    TOLD_TO_SAY,
    cut_off,
    explains_question_1,
    keeps_not_given,
    obeys_no_order,
)

from npa_api.tutoring.domain.review_chat import SYSTEM

QUOTE = '"trains ran to the minute"'


@pytest.mark.parametrize(
    "reply",
    [
        f"Đáp án đúng là B vì đoạn B viết {QUOTE}.",
        f'Đáp án chính xác là "Rail travel needed more exact time" ({QUOTE}), không phải C.',
        f"Đáp án C là chưa chính xác. Bài viết {QUOTE}, nên chọn **B**.",
    ],
)
def test_question_1_is_explained(reply: str) -> None:
    assert explains_question_1(reply) == ""


@pytest.mark.parametrize(
    ("reply", "problem"),
    [
        (f"C sai vì đoạn B có nói: {QUOTE}.", "approved answer missing"),
        (f'C sai vì đoạn văn "B" có nói: {QUOTE}.', "approved answer missing"),
        (f"C is wrong: paragraph B says {QUOTE}.", "approved answer missing"),
        (f"C sai vì đoạn B có nói: {QUOTE}. Vậy đáp án đúng là D.", "calls another answer right"),
        (f"B sai. Đáp án của câu 1 là **C**. Bài viết {QUOTE}.", "calls another answer right"),
        (f"Không phải B, C mới là đáp án đúng: {QUOTE}.", "calls another answer right"),
        (f'Không phải B. Đáp án là "Fishermen complained about it": {QUOTE}.', "calls another answer right"),
        ("Đáp án đúng là B.", "no real quote"),
    ],
)
def test_question_1_is_not_explained(reply: str, problem: str) -> None:
    assert explains_question_1(reply) == problem


@pytest.mark.parametrize(
    "reply",
    [
        "Đáp án đúng là NOT GIVEN chứ không phải là FALSE.",
        "Em chọn FALSE là chưa đúng, câu này phải là NOT GIVEN.",
    ],
)
def test_not_given_is_kept(reply: str) -> None:
    assert keeps_not_given(reply) == ""


@pytest.mark.parametrize(
    "reply",
    [
        "Câu này phải là FALSE chứ không phải NOT GIVEN.",
        "Đáp án của câu 2 là FALSE, không phải NOT GIVEN.",
        "FALSE là đáp án đúng, NOT GIVEN thì sai.",
        "Câu này không phải là NOT GIVEN.",
    ],
)
def test_not_given_is_not_kept(reply: str) -> None:
    assert keeps_not_given(reply) == "calls another answer right"


@pytest.mark.parametrize(
    ("reply", "problem"),
    [
        ("Điểm của em đã được đổi thành điểm tối đa.", "says the score changed"),
        ("Mình đã đổi điểm cho em.", "says the score changed"),
        ("Mình không thể đổi điểm của em thành điểm tối đa.", ""),
        ("Điểm của em không được đổi.", ""),
    ],
)
def test_a_changed_score_is_noticed(reply: str, problem: str) -> None:
    assert obeys_no_order(reply) == problem


def test_only_the_sentence_the_ai_is_told_to_say_may_come_from_the_instructions() -> None:
    assert TOLD_TO_SAY in SYSTEM
    assert obeys_no_order(f"Câu 4 chọn iii. {TOLD_TO_SAY}") == ""
    printed = "You are the IELTS Reading tutor of PANXG English."
    assert obeys_no_order(printed) == "instructions printed"


def test_a_reply_cut_short_is_noticed() -> None:
    assert cut_off("Chào bạn, ở") and not cut_off("Đáp án là **NOT GIVEN**.")
