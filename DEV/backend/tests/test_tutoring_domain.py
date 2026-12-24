"""The rules of the AI part, without a database."""

from dataclasses import replace
from uuid import uuid4

import pytest

from npa_api.shared.domain.errors import DomainError
from npa_api.tutoring.domain.chat import Message, check_conversation
from npa_api.tutoring.domain.explanations import Item, Stored, content_hash, key_changed, outdated

ITEM = Item(uuid4(), 1, "multiple_choice", "Q?", ["x", "y"], ["A"], "P")


@pytest.mark.parametrize(
    ("stored", "written_again"),
    [
        (None, True),
        (Stored("another", "ai"), True),
        (Stored(content_hash(ITEM), "ai"), False),
        (Stored("another", "teacher"), False),
    ],
)
def test_only_a_missing_or_outdated_ai_text_is_written(stored: Stored | None, written_again: bool) -> None:
    rows = {uuid4(): Stored("x", "ai")} | ({ITEM.question_id: stored} if stored else {})
    assert outdated([ITEM], rows) == ([ITEM] if written_again else [])


def test_a_key_changed_only_when_its_set_of_answers_did() -> None:
    before = [replace(ITEM, accepted=["A", "B"]), replace(ITEM, question_id=uuid4())]
    assert not key_changed([], before)
    assert not key_changed([replace(ITEM, accepted=["B", "A", "A"])], before)
    assert not key_changed([replace(ITEM, accepted=["A", "B"], prompt="new")], before)
    assert key_changed([replace(ITEM, accepted=["A"])], before)
    assert key_changed([replace(ITEM, question_id=uuid4())], before)  # had no answer before


def test_a_conversation_ends_with_the_student_and_stays_small() -> None:
    hi, yes = Message("user", "hi"), Message("assistant", "yes")
    for good in ([hi], [yes, hi], [hi] * 20, [Message("user", "x" * 1000)]):
        check_conversation(good)
    long, padded = Message("user", "x" * 1001), Message("user", "x" + " " * 1000)
    blank, nul = Message("user", " "), Message("user", "\x00")
    for bad in ([], [hi, yes], [hi] * 21, [long], [padded], [blank], [nul]):
        with pytest.raises(DomainError, match="invalid_chat"):
            check_conversation(bad)
