"""What reading a file in the background needs from outside. `worker.py` supplies the real thing."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol
from uuid import UUID

from ...shared.domain.identity import Identity
from ..domain.asset import AssetKind
from ..domain.ocr import OcrPage, Rows
from ..domain.test import Status
from .ports import KeyStore, TestStore
from .structure import StructureBody


class OcrProvider(Protocol):
    def read(self, path: Path) -> list[OcrPage]:
        """The file may be gone from `path` afterwards. Raises `OcrError`."""
        ...


Parser = Callable[[Rows], StructureBody]  # costs money


@dataclass(frozen=True)
class Claim:
    """One attempt at a job. A later attempt has another number, which is how an old one is kept out."""

    id: UUID
    asset_id: UUID
    teacher_id: UUID
    attempts: int

    @property
    def identity(self) -> Identity:
        return Identity(self.teacher_id, "teacher", self.teacher_id)


@dataclass(frozen=True)
class JobFile:
    test_id: UUID
    kind: AssetKind
    storage_key: str
    page_count: int | None
    has_text_layer: bool | None
    status: Status  # of the test


class ClaimedJob(Protocol):
    """The job and its page text. A write that returns False changed nothing, because this attempt no longer
    owns the job: its lease ran out, or the file was replaced."""

    def file(self) -> JobFile | None: ...

    def hold(self) -> bool:
        """No other worker can take the job until the transaction ends. False as above."""
        ...

    def lock_test(self, test_id: UUID) -> Status | None:
        """Taken before the job, as a file swap does. Unlike a teacher's change it takes any status."""
        ...

    def finish(self, now: datetime) -> bool: ...

    def fail_locked(self, now: datetime) -> None:
        """Final, not retried: a test that left draft does not come back."""
        ...

    def fail_no_answers(self) -> None:
        """Final. Only after `finish` in the same transaction."""
        ...

    def texts(self) -> Rows: ...

    def replace_texts(self, rows: Rows) -> None:
        """Only after `hold` or `finish` in the same transaction."""
        ...

    def has_questions(self, test_id: UUID) -> bool: ...


@dataclass(frozen=True)
class OcrWork:
    """One transaction under the identity of the teacher who owns the job."""

    job: ClaimedJob
    tests: TestStore
    keys: KeyStore


BeginOcr = Callable[[Claim], AbstractContextManager[OcrWork]]
