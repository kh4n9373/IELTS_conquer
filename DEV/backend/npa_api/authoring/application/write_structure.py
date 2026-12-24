"""Replaces the questions of a draft and keeps its key in step. Shared with the OCR worker."""

from typing import Any
from uuid import UUID

from ..domain.answer_key import split_sent
from ..domain.structure import changed_questions
from .ports import KeyStore, TestStore
from .structure import StructureBody


def write_structure(
    tests: TestStore, keys: KeyStore, test_id: UUID, teacher_id: UUID, body: StructureBody
) -> dict[str, Any]:
    """The caller has locked the draft test. Returns audit counts."""
    old = tests.shapes(test_id)
    tests.replace_structure(test_id, teacher_id, body)
    new = {number: (kind, limit, options) for _, number, kind, limit, _, _, options in body.rows()}

    removed = cleared = 0
    key = keys.latest_version(test_id)
    if key is not None:
        removed = keys.delete_others(key.id, new)
        cleared = keys.clear_reviews(key.id, changed_questions(old, new))

    typed, emptied = split_sent({q.number: q.answers for s in body.sections for q in s.questions})
    if typed or emptied:
        key = keys.latest_version(test_id, create=True)
        assert key is not None  # noqa: S101
        keys.upsert(key.id, typed, "manual")
        # The teacher typed these beside their questions, so they need no second review in step 3.
        keys.review_typed(key.id, teacher_id, typed)
        keys.delete(key.id, emptied)
    return {
        "sections": len(body.sections),
        "questions": len(new),
        "keyItemsRemoved": removed,
        "keyReviewsCleared": cleared,
        "answersSet": len(typed),
    }
