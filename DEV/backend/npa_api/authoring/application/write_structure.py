"""Replaces the questions of a draft and keeps its key in step. Shared with the OCR worker."""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from ...shared.domain.answers import lettered, typed_ahead
from ..domain.answer_key import Correction, StoredAnswer, split_sent
from ..domain.structure import changed_questions, kept_questions
from .ports import KeyStore, TestStore
from .structure import QuestionBody, StructureBody


def write_structure(
    tests: TestStore,
    keys: KeyStore,
    test_id: UUID,
    teacher_id: UUID,
    body: StructureBody,
    page: int | None = None,
    new_ids: Mapping[int, UUID] | None = None,
) -> tuple[dict[str, Any], dict[int, list[str]]]:
    """The caller has locked the draft test. `page` is the open page this comes from. Returns audit counts,
    and the stored answers by number where they are not the ones sent."""
    new_ids = new_ids or {}
    old, ids = tests.shapes(test_id), tests.question_ids(test_id)
    kept = kept_questions(ids, [n for _, n, *_ in body.rows()], {**body.ids(), **new_ids})
    id_of = {number: i for i, number in ids.items()}
    use = {**new_ids, **{n: id_of[was] for n, was in kept.items()}}
    tests.replace_structure(test_id, teacher_id, body, use)
    if {was: n for n, was in kept.items()} != {n: n for n in ids.values()}:
        tests.mark_renumbered(test_id)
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

    # Answers typed before the stored one was corrected elsewhere, or by a page that had not seen it.
    unseen = {
        n: c
        for n, q in sent.items()
        if page is not None and q.typedAt and q.answerFrom == "typing" and n in stored
        if (c := stored[n].correction) and not c.known_to(page, q.typedAt.number, q.typedAt.revision)
    }
    # The stored answer stays. Unless this page typed it, nobody knows which is newer: it waits for a review.
    stands = {
        n
        for n, c in unseen.items()
        if sent[n].answers != stored[n].answers and (c.page in (page, None) or not sent[n].answers)
    }
    if key is not None:
        cleared += keys.clear_reviews(key.id, [n for n in stands if unseen[n].page != page])

    def to_store(q: QuestionBody) -> bool:
        if q.number in stands:
            return False
        if q.answerFrom is None:
            return q.number not in stored or q.answers != stored[q.number].answers
        # An answer the page only holds never replaces the key. It is stored, unreviewed, for a question
        # that was deleted elsewhere in the meantime.
        return q.answerFrom == "typing" or (q.number not in kept and bool(q.answers))

    typed, emptied = split_sent({n: q.answers for n, q in sent.items() if to_store(q)})
    if typed or emptied:
        key = keys.latest_version(test_id, create=True)
        assert key is not None  # noqa: S101
        # Another page typed the stored answer and this one had not seen it. The last save wins, as between
        # any two pages, but it waits for a review, also when it is sent again.
        guessed = {n: unseen[n] for n in typed if n in unseen and unseen[n].page not in (page, None)}
        for n, answers in typed.items():
            at = sent[n].typedAt
            decided = Correction(0, page, at.number) if page is not None and at else None
            keys.upsert(key.id, {n: answers}, "manual", guessed.get(n, decided))
            if n in guessed and answers != stored[n].answers:
                keys.flag(key.id, n)
        # The teacher typed these beside their questions, so they need no second review in step 3.
        own = [n for n in typed if sent[n].answerFrom in (None, "typing") and n not in guessed]
        keys.review_typed(key.id, teacher_id, own)
        keys.delete(key.id, emptied)
    now = {} if key is None else {n: item.answers for n, item in keys.answers(key.id).items()}
    counts = {
        "sections": len(body.sections),
        "questions": len(new),
        "keyItemsRemoved": removed,
        "keyReviewsCleared": cleared,
        "answersSet": len(typed),
    }
    differs = [n for n, q in sent.items() if q.answers is not None and q.answers != now.get(n, [])]
    return counts, {n: now.get(n, []) for n in differs}
