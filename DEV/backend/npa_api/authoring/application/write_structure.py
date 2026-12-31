"""Replaces the questions of a draft and keeps its key in step. Shared with the OCR worker."""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from ...shared.domain.answers import lettered, typed_ahead
from ..domain.answer_key import NO_PAGE, Correction, StoredAnswer, split_sent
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

    # The answers typed since the last save, with when. Old pages cannot say when, and get no order.
    me = -1 if page is None else page
    typing = {
        n: q.typedAt for n, q in sent.items() if page is not None and q.typedAt and q.answerFrom == "typing"
    }
    decided = tests.decisions(test_id, me) if typing else {}
    # When this page typed the stored answer, and when it last decided on the question.
    wrote = {n: stored[n].typed_at(me) if n in stored else -1 for n in typing}
    last = {n: max(wrote[n], decided.get(use[n], -1) if n in use else -1) for n in typing}
    same = {n for n in typing if n in stored and sent[n].answers == stored[n].answers}

    # Typed before a later decision of this page. If that one was the same answer, both count.
    late = {n for n, at in typing.items() if last[n] > at.number and not (n in same and wrote[n] == last[n])}
    # Typed before this page asked to approve another answer, and was refused. Nothing decided since.
    refusals = tests.decisions(test_id, me, refused=True) if typing else {}
    refused = {
        n for n, at in typing.items() if n in use and refusals.get(use[n], -1) > max(last[n], at.number)
    }
    # Typed by a page that had not seen the stored answer.
    unseen = {
        n: c
        for n, at in typing.items()
        if n not in late and n in stored
        if (c := stored[n].correction) and not c.known_to(me, at.number, at.revision)
    }
    approved = tests.decisions(test_id, NO_PAGE) if unseen else {}

    def imported(n: int) -> bool:
        """An import this page had not seen, also when another page has approved it since."""
        was = approved.get(use[n], 0) if n in use and stored[n].origin != "manual" else 0
        return unseen[n].page is None or typing[n].revision < was

    # An imported answer stays, and so does any answer against an empty one, but it waits for a review.
    stands = {n for n in unseen if n not in same and (imported(n) or not sent[n].answers)}
    # Turned down here, then decided on by another page: the answer stays that page's.
    others = {
        n for n in refused & same - unseen.keys() if (c := stored[n].correction) and c.page is not None
    }
    if key is not None:
        cleared += keys.clear_reviews(key.id, stands)
    if latest := {use[n]: max(last[n], at.number) for n, at in typing.items() if n in use}:
        tests.record_decisions(test_id, me, latest)

    def to_store(q: QuestionBody) -> bool:
        if q.number in stands | late | others:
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
        guessed = {n for n in typed if n in unseen and unseen[n].page is not None}
        for n, answers in typed.items():
            decision = Correction(0, me, typing[n].number) if n in typing else None
            keys.upsert(key.id, {n: answers}, "manual", unseen[n] if n in guessed else decision)
            if n in guessed and answers != stored[n].answers:
                keys.flag(key.id, n)
        # The teacher typed these beside their questions, so they need no second review in step 3.
        own = [n for n in typed if sent[n].answerFrom in (None, "typing") and n not in guessed | refused]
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
