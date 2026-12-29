"""Correct the key of a published test (Sửa đáp án), and read back what each correction changed.
Admins can read the audit log, so it gets question numbers and counts, never an answer."""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.answer_key import changed_answers, require_questions, require_usable
from .ports import Begin, BeginCorrection, Row
from .tests import lock_test


@dataclass(frozen=True)
class CorrectAnswerKey:
    begin: BeginCorrection
    now: Clock

    def __call__(
        self, identity: Identity, test_id: UUID, base_version: int, answers: Mapping[int, list[str]]
    ) -> Row:
        """A new approved version, and every finished attempt graded with it, all or nothing."""
        with self.begin(identity) as work:
            test = lock_test(work.tests, test_id)
            test.require_correctable()
            questions = work.tests.shapes(test_id)
            require_questions(answers, questions)
            current = work.keys.latest_version(test_id)
            assert current is not None  # noqa: S101  # a published test has an approved key
            current.require_version(base_version)
            changes = changed_answers(work.keys.answers(current.id), answers)
            require_usable(changes, questions, work.tests.grouped(test_id))
            numbers = sorted(changes)
            new = work.keys.add_next(test_id, test.teacher_id, current)
            work.keys.upsert(new.id, changes, "manual")
            work.keys.review(new.id, numbers, identity.user_id, self.now())
            # Approval comes last: it freezes the version.
            work.keys.approve(new.id, identity.user_id, self.now())
            # The time is read after the lock: it decides whether a score was already released.
            regraded, changed = work.regrade(test_id, new.id, self.now())
            work.rewrite_explanations(test_id)
            after = {
                "questions": numbers,
                "count": len(numbers),
                "fromVersion": current.version,
                "toVersion": new.version,
                "regraded": regraded,
                "scoreChanged": changed,
            }
            work.audit(action="key.correct", entity="test", entity_id=test_id, after=after)
        return {"version": new.version, "regraded": regraded, "scoreChanged": changed}


def _score(row: Row, prefix: str) -> Row:
    out = {"correct": row[f"{prefix}_correct"], "total": row[f"{prefix}_total"]}
    if row[f"{prefix}_band"] is not None:  # key absent, never null, for tests without a band
        out["band"] = row[f"{prefix}_band"]
    return out


@dataclass(frozen=True)
class CorrectionHistory:
    begin: Begin

    def __call__(self, identity: Identity, test_id: UUID) -> Row:
        """Every correction of the test, newest first."""
        with self.begin(identity) as work:
            if not work.key_rows.hold(test_id):
                raise DomainError("not_found")
            head = work.key_rows.history_head(test_id)
            versions = work.key_rows.history_versions(test_id)
            runs = work.key_rows.history_regrades(test_id)
        corrections = []
        for v in versions:
            own = [r for r in runs if r["key_version_id"] == v["id"]]
            attempts = [
                {k: x for k, x in r.items() if k != "key_version_id" and k[:4] not in ("old_", "new_")}
                | {"before": _score(r, "old"), "after": _score(r, "new")}
                for r in own
                if r["old_correct"] != r["new_correct"]
            ]
            corrections.append(
                {k: value for k, value in v.items() if k != "id"}
                | {"regraded": len(own), "scoreChanged": len(attempts), "attempts": attempts}
            )
        return head | {"corrections": corrections}
