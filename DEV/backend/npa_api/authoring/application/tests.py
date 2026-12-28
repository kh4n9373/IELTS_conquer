"""Create, change, publish and archive a test. One class per action, one transaction per call."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.readiness import readiness
from ..domain.test import Test
from .ports import Begin, NewTest, Row, TestStore
from .structure import StructureSave
from .test_queries import detail, load
from .write_structure import write_structure


def lock_test(tests: TestStore, test_id: UUID) -> Test:
    """Another teacher's test is not found."""
    test = tests.lock(test_id)
    if test is None:
        raise DomainError("not_found")
    return test


def lock_draft(tests: TestStore, test_id: UUID) -> Test:
    test = lock_test(tests, test_id)
    test.require_draft()
    return test


@dataclass(frozen=True)
class CreateTest:
    begin: Begin

    def __call__(self, identity: Identity, new: NewTest) -> Row:
        with self.begin(identity) as work:
            test_id = work.tests.add(identity.user_id, new)
            work.audit(
                action="test.create",
                entity="test",
                entity_id=test_id,
                after={
                    "title": new.title,
                    "testType": new.test_type,
                    "sourceType": new.source_type,
                    "authoring": new.authoring,
                },
            )
            return load(work.rows, test_id)


@dataclass(frozen=True)
class UpdateTest:
    begin: Begin

    def __call__(self, identity: Identity, test_id: UUID, changes: dict[str, Any]) -> Row:
        """`changes` holds only what the teacher sent, named as in the response."""
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            before = load(work.rows, test_id)
            work.tests.update(test_id, changes)
            work.audit(
                action="test.update",
                entity="test",
                entity_id=test_id,
                before={name: before[name] for name in changes},
                after=changes,
            )
            return load(work.rows, test_id)


@dataclass(frozen=True)
class SaveStructure:
    begin: Begin

    def __call__(self, identity: Identity, test_id: UUID, body: StructureSave) -> Row:
        """A save older than one already accepted from the same page is answered with what is stored."""
        with self.begin(identity) as work:
            # The test is locked first: inserting before this would let unique-key errors
            # reveal another tenant's structure.
            test = lock_draft(work.tests, test_id)
            if body.save and not work.tests.accept_save(test_id, body.save.page, body.save.number):
                return detail(work.rows, test_id)
            page = body.save.page if body.save else None
            counts, kept = write_structure(
                work.tests, work.keys, test_id, test.teacher_id, body, page, body.new_ids(test_id)
            )
            work.audit(action="test.structure", entity="test", entity_id=test_id, after=counts)
            saved = detail(work.rows, test_id)
            # Told only to the page that sent something else, so it shows what is stored.
            if page is not None and kept:
                saved["keptAnswers"] = [{"number": n, "answers": answers} for n, answers in kept.items()]
            return saved


@dataclass(frozen=True)
class NotReady:
    blockers: list[str]


@dataclass(frozen=True)
class PublishTest:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, test_id: UUID) -> Row | NotReady:
        with self.begin(identity) as work:
            lock_draft(work.tests, test_id)
            found = work.rows.for_readiness(test_id)
            assert found is not None  # noqa: S101  # locked above
            blockers = readiness(*found)
            if blockers:
                return NotReady(blockers)
            key = work.keys.latest_version(test_id)
            assert key is not None  # noqa: S101  # a ready test has a full key
            work.keys.approve(key.id, identity.user_id, self.now())
            work.tests.publish(test_id, self.now())
            work.audit(
                action="test.publish",
                entity="test",
                entity_id=test_id,
                after={"keyVersion": key.version, "questions": len(found.questions)},
            )
            return load(work.rows, test_id)


@dataclass(frozen=True)
class ArchiveTest:
    begin: Begin

    def __call__(self, identity: Identity, test_id: UUID) -> Row:
        with self.begin(identity) as work:
            test = lock_test(work.tests, test_id)
            if test.status != "archived":  # a second click is not an error
                test.require_published()
                work.tests.archive(test_id)
                work.audit(
                    action="test.archive", entity="test", entity_id=test_id, before={"status": "published"}
                )
            return load(work.rows, test_id)
