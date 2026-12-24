"""What the use cases need from outside. `bootstrap.py` supplies the real thing."""

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NamedTuple, Protocol
from uuid import UUID

from ...shared.domain.identity import Identity
from ..domain.answer_key import AnswerKey, Origin
from ..domain.structure import Shape
from ..domain.test import Authoring, SourceType, Test, TestType
from .structure import StructureBody

Row = dict[str, Any]


@dataclass(frozen=True)
class NewTest:
    title: str
    source_type: SourceType
    test_type: TestType
    duration_minutes: int
    authoring: Authoring


class TestStore(Protocol):
    """Writes, and the reads a write decides on."""

    def add(self, teacher_id: UUID, new: NewTest) -> UUID: ...

    def lock(self, test_id: UUID) -> Test | None:
        """Until the transaction ends nobody else can change, publish or archive the test, or write its
        questions or its key."""
        ...

    def update(self, test_id: UUID, changes: Mapping[str, Any]) -> None:
        """`changes` uses the names of the response, e.g. `testType`."""
        ...

    def shapes(self, test_id: UUID) -> dict[int, Shape]: ...

    def replace_structure(self, test_id: UUID, teacher_id: UUID, body: StructureBody) -> None: ...

    def publish(self, test_id: UUID, at: datetime) -> None: ...

    def archive(self, test_id: UUID) -> None: ...


class KeyStore(Protocol):
    """The answer key of a test whose row this transaction has locked."""

    def latest_version(self, test_id: UUID, *, create: bool = False) -> AnswerKey | None:
        """Approved or not. With `create`, a test without a key gets version 1: only the lock on the test
        row keeps two requests from both creating it."""
        ...

    def upsert(self, version_id: UUID, items: Mapping[int, Sequence[str]], origin: Origin) -> None:
        """A changed answer loses its review; an unchanged one keeps it."""
        ...

    def review_typed(self, version_id: UUID, teacher_id: UUID, numbers: Collection[int]) -> None: ...

    def clear_reviews(self, version_id: UUID, numbers: Collection[int]) -> int:
        """How many were reviewed."""
        ...

    def delete(self, version_id: UUID, numbers: Collection[int]) -> None: ...

    def delete_others(self, version_id: UUID, numbers: Collection[int]) -> int:
        """Deletes every answer except these. Returns how many."""
        ...

    def approve(self, version_id: UUID, by: UUID, at: datetime) -> None:
        """Freezes the version."""
        ...


class ReadinessRows(NamedTuple):
    """In the order `readiness` takes them. `items` come from the latest key version."""

    test: Row
    assets: list[Row]
    sections: list[Row]
    questions: list[Row]
    items: list[Row]


class TestRows(Protocol):
    """Plain rows for the screens, named as in the response."""

    def all(self) -> list[Row]: ...

    def one(self, test_id: UUID) -> Row | None: ...

    def student_pdf(self, test_id: UUID) -> Row | None: ...

    def ocr(self, test_id: UUID) -> Row | None: ...

    def sections(self, test_id: UUID) -> list[Row]:
        """Each with its `questions`."""
        ...

    def for_readiness(self, test_id: UUID) -> ReadinessRows | None: ...


class Audit(Protocol):
    def __call__(
        self, *, action: str, entity: str, entity_id: UUID | str, before: Any = None, after: Any = None
    ) -> None: ...


@dataclass(frozen=True)
class Work:
    """One transaction under the teacher's identity: everything is written, or nothing."""

    tests: TestStore
    keys: KeyStore
    rows: TestRows
    audit: Audit


Begin = Callable[[Identity], AbstractContextManager[Work]]
