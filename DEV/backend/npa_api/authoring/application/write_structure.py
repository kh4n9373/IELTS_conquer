"""Replaces the questions of a draft and keeps its key in step. Shared with the OCR worker."""

from typing import Any
from uuid import UUID

from ...shared.domain.answers import lettered, typed_ahead
from ..domain.answer_key import StoredAnswer, split_sent
from ..domain.structure import changed_questions, kept_questions
from .ports import KeyStore, TestStore
from .structure import QuestionBody, StructureBody


def write_structure(
    tests: TestStore, keys: KeyStore, test_id: UUID, teacher_id: UUID, body: StructureBody
) -> dict[str, Any]:
    """The caller has locked the draft test. Returns audit counts."""
    old, ids = tests.shapes(test_id), tests.question_ids(test_id)
    kept = kept_questions(ids, [n for _, n, *_ in body.rows()], body.ids())
    id_of = {number: i for i, number in ids.items()}
    tests.replace_structure(test_id, teacher_id, body, {n: id_of[was] for n, was in kept.items()})
    new = {number: (kind, limit, options) for _, number, kind, limit, _, _, options in body.rows()}

    sent = {q.number: q for s in body.sections for q in s.questions}

    def still_writing(number: int) -> bool:
        """The teacher's own answer stands while its options follow: typed on this visit, or typed before
        and none of the options so far, so it did not mean another one."""
        q, item = sent.get(number), stored.get(number)
        if q is None or item is None or q.answers != item.answers:
            return False
        kind, _, options = old[kept[number]]
        if q.answerFrom == "stored" and lettered(kind) and q.questionType != kind:
            return False
        ahead = item.origin == "manual" and typed_ahead(kind, options, item.answers)
        return q.answerFrom == "typed" or (q.answerFrom == "stored" and ahead)

    removed = cleared = 0
    stored: dict[int, StoredAnswer] = {}
    key = keys.latest_version(test_id)
    if key is not None:
        removed = keys.delete_others(key.id, set(kept.values()))
        keys.renumber(key.id, {was: n for n, was in kept.items() if was != n})
        stored = keys.answers(key.id)
        changed = changed_questions({n: old[was] for n, was in kept.items()}, new)
        cleared = keys.clear_reviews(key.id, [n for n in changed if not still_writing(n)])

    def to_store(q: QuestionBody) -> bool:
        if q.answerFrom is None:
            return q.number not in stored or q.answers != stored[q.number].answers
        # An answer the page only holds never replaces the key. It is stored, unreviewed, for a question
        # that was deleted elsewhere in the meantime.
        return q.answerFrom == "typing" or (q.number not in kept and bool(q.answers))

    typed, emptied = split_sent({n: q.answers for n, q in sent.items() if to_store(q)})
    if typed or emptied:
        key = keys.latest_version(test_id, create=True)
        assert key is not None  # noqa: S101
        keys.upsert(key.id, typed, "manual")
        # The teacher typed these beside their questions, so they need no second review in step 3.
        keys.review_typed(key.id, teacher_id, [n for n in typed if sent[n].answerFrom in (None, "typing")])
        keys.delete(key.id, emptied)
    return {
        "sections": len(body.sections),
        "questions": len(new),
        "keyItemsRemoved": removed,
        "keyReviewsCleared": cleared,
        "answersSet": len(typed),
    }
