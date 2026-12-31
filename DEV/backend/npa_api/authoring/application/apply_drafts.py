"""Writes the answers read from a key file into the draft key. Shared with the OCR worker."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from ..domain.answer_key import Correction, Origin
from ..domain.key_import import KeyDraft, decide, doubt, for_question
from .ports import KeyStore, Row, TestStore


@dataclass
class Applied:
    counts: dict[str, int] = field(
        default_factory=lambda: {"filled": 0, "flagged": 0, "kept": 0, "unmatched": 0}
    )
    conflicts: list[int] = field(
        default_factory=list
    )  # reviewed, and the file says something else
    notes: list[Row] = field(default_factory=list)  # what the teacher should know about a question, and why
    unmatched: list[int] = field(default_factory=list)  # numbers of the file that are no question here


def apply_drafts(
    tests: TestStore,
    keys: KeyStore,
    test_id: UUID,
    drafts: Sequence[KeyDraft],
    origin: Origin,
    typed: Collection[int] = (),
) -> Applied:
    """The caller has locked the draft test. `typed`: questions whose answer the teacher typed and the server
    may not have yet; the file leaves them alone."""
    questions, grouped = tests.shapes(test_id), tests.grouped(test_id)
    key = keys.latest_version(test_id)
    stored = {} if key is None else keys.answers(key.id)
    done = Applied()
    counts = done.counts

    def note(draft: KeyDraft, reason: str) -> None:
        done.notes.append({"number": draft.number, "reason": reason, "file": draft.answers})

    correction: Correction | None = None
    for found in drafts:
        draft = for_question(found, grouped)
        decision = decide(draft, questions, stored.get(draft.number), grouped)
        held = stored.get(draft.number)
        if decision != "unmatched" and draft.number in typed:
            counts["kept"] += 1
            note(draft, "kept")
            continue
        if decision == "unmatched":
            counts["unmatched"] += 1
            done.unmatched.append(draft.number)
        elif decision == "keep":
            counts["kept"] += 1
            if held is not None and not held.reviewed:
                note(draft, "kept")
        elif decision == "conflict":
            assert key is not None  # noqa: S101  # it holds the reviewed answer
            counts["kept"] += 1
            done.conflicts.append(draft.number)
            note(draft, "conflict")
            keys.flag(key.id, draft.number)
        elif decision == "empty":
            counts["flagged"] += 1
            if key is not None and draft.number in stored:
                # An answer from an older file must not look clean.
                keys.mark_source(key.id, draft, flagged=True)
                note(draft, "blank")
        else:
            # Only here: a file with nothing usable must not leave an empty version.
            key = key or keys.latest_version(test_id, create=True)
            assert key is not None  # noqa: S101
            why = doubt(draft, questions, grouped)
            flagged = why is not None
            if why is not None:
                note(draft, why)
            correction = correction or Correction(tests.next_key_revision(test_id))
            keys.upsert(key.id, {draft.number: draft.answers}, origin, correction)
            keys.mark_source(key.id, draft, flagged=flagged)
            counts["filled"] += 1
            counts["flagged"] += int(flagged)
    return done
