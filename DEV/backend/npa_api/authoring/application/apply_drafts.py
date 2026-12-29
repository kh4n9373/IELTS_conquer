"""Writes the answers read from a key file into the draft key. Shared with the OCR worker."""

from collections.abc import Sequence
from uuid import UUID

from ..domain.answer_key import Correction, Origin
from ..domain.key_import import KeyDraft, decide
from .ports import KeyStore, TestStore


def apply_drafts(
    tests: TestStore, keys: KeyStore, test_id: UUID, drafts: Sequence[KeyDraft], origin: Origin
) -> tuple[dict[str, int], list[int]]:
    """The caller has locked the draft test. Returns the counts and the reviewed questions whose answer
    differs from this file."""
    questions, grouped = tests.shapes(test_id), tests.grouped(test_id)
    key = keys.latest_version(test_id)
    stored = {} if key is None else keys.answers(key.id)
    counts = {"filled": 0, "flagged": 0, "kept": 0, "unmatched": 0}
    conflicts: list[int] = []
    correction: Correction | None = None
    for draft in drafts:
        decision = decide(draft, questions, stored.get(draft.number), grouped)
        if decision == "unmatched":
            counts["unmatched"] += 1
        elif decision == "keep":
            counts["kept"] += 1
        elif decision == "conflict":
            assert key is not None  # noqa: S101  # it holds the reviewed answer
            counts["kept"] += 1
            conflicts.append(draft.number)
            keys.flag(key.id, draft.number)
        elif decision == "empty":
            counts["flagged"] += 1
            if key is not None and draft.number in stored:
                # An answer from an older file must not look clean.
                keys.mark_source(key.id, draft, flagged=True)
        else:
            # Only here: a file with nothing usable must not leave an empty version.
            key = key or keys.latest_version(test_id, create=True)
            assert key is not None  # noqa: S101
            flagged = decision == "fill_flagged"
            correction = correction or Correction(tests.next_key_revision(test_id))
            keys.upsert(key.id, {draft.number: draft.answers}, origin, correction)
            keys.mark_source(key.id, draft, flagged=flagged)
            counts["filled"] += 1
            counts["flagged"] += int(flagged)
    return counts, conflicts
