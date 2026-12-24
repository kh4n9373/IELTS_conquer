"""Adds questions from `panxg-exam/v1` JSON written by an AI to a manual (typed) test."""

from dataclasses import dataclass
from uuid import UUID

from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.structure import require_room
from .exam_import import check, summary, to_manual
from .ports import Begin, Row
from .test_queries import detail
from .tests import lock_draft


def import_report(text: str) -> Row:
    doc, errors, warnings = check(text)
    return {
        "ok": doc is not None,
        "errors": errors,
        "warnings": warnings,
        "summary": summary(doc) if doc is not None else None,
    }


@dataclass(frozen=True)
class ImportQuestions:
    begin: Begin

    def __call__(self, identity: Identity, test_id: UUID, text: str) -> Row:
        """The questions follow the ones already there. The test's own details stay as the teacher set
        them, and every imported answer waits for a review."""
        doc, _, _ = check(text)
        if doc is None:
            raise DomainError("import_invalid")
        found = summary(doc)
        with self.begin(identity) as work:
            test = lock_draft(work.tests, test_id)
            test.require_manual()
            key = work.keys.latest_version(test_id)
            if key is not None:
                key.require_unapproved()
            last = work.tests.last(test_id)
            require_room(last.number, found["questions"])
            key = work.keys.latest_version(test_id, create=True)
            assert key is not None  # noqa: S101
            # Answers left behind by deleted questions must not land on the new numbers.
            work.keys.delete_above(key.id, last.number)
            sections = to_manual(doc, last.number)
            work.tests.append(test_id, test.teacher_id, last.position, sections)
            work.keys.add_imported(key.id, test.teacher_id, [q for s in sections for q in s["questions"]])
            after = {name: found[name] for name in ("sections", "questions", "uncertain")}
            work.audit(action="test.import", entity="test", entity_id=test_id, after=after)
            return detail(work.rows, test_id)
