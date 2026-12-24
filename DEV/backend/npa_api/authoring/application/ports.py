"""What the use cases need from outside. `bootstrap.py` supplies the real thing."""

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, Protocol
from uuid import UUID

from ...shared.application.audit import Audit
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.answer_key import AnswerKey, Origin
from ..domain.asset import Asset, AssetKind, OcrJob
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


class LastNumbers(NamedTuple):
    """The highest question number and section position of a test, 0 when it has none."""

    number: int
    position: int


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

    def last(self, test_id: UUID) -> LastNumbers: ...

    def append(self, test_id: UUID, teacher_id: UUID, position: int, sections: Sequence[Row]) -> None:
        """After `position`, in the form `exam_import.to_manual` gives them."""
        ...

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

    def delete_above(self, version_id: UUID, number: int) -> None: ...

    def add_imported(self, version_id: UUID, teacher_id: UUID, questions: Sequence[Row]) -> None:
        """None is reviewed. The ones the AI was unsure about are flagged, with its reason."""
        ...

    def forget_source(self, test_id: UUID) -> None:
        """The key file was replaced. Regions point into the old one, and imported answers came from it,
        so the unreviewed ones must be checked again. Approved versions are left alone."""
        ...

    def approve(self, version_id: UUID, by: UUID, at: datetime) -> None:
        """Freezes the version."""
        ...


@dataclass(frozen=True)
class PdfInfo:
    page_count: int
    has_text_layer: bool
    sha256: str


class PdfRejected(DomainError):
    """The file is not one we accept. The code says why."""


ReplaceWithPdf = Callable[[Path, str], None]  # an image and its media type; the file is overwritten
InspectPdf = Callable[[Path], PdfInfo]


class AssetStore(Protocol):
    """At most one file of each kind per test."""

    def find(self, test_id: UUID, kind: AssetKind) -> Asset | None: ...

    def remove(self, test_id: UUID, kind: AssetKind) -> str | None:
        """Also removes its OCR jobs and page texts. Returns its storage key."""
        ...

    def add(
        self, test_id: UUID, teacher_id: UUID, kind: AssetKind, storage_key: str, size: int, info: PdfInfo
    ) -> UUID: ...

    def approve_ocr(self, asset_id: UUID, by: UUID, at: datetime) -> None: ...


class OcrQueue(Protocol):
    def lock_latest(self, asset_id: UUID) -> OcrJob | None:
        """No worker can take or finish the job until the transaction ends."""
        ...

    def delete(self, job_id: UUID) -> None: ...

    def add(self, asset_id: UUID, teacher_id: UUID) -> None:
        """The worker runs it only when the file is approved for OCR."""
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


@dataclass(frozen=True)
class Work:
    """One transaction under the teacher's identity: everything is written, or nothing."""

    tests: TestStore
    keys: KeyStore
    assets: AssetStore
    ocr_jobs: OcrQueue
    rows: TestRows
    audit: Audit


Begin = Callable[[Identity], AbstractContextManager[Work]]
