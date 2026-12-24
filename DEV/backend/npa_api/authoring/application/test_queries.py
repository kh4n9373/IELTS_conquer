"""What the test screens show. Reads rows directly, without building a `Test`."""

from dataclasses import dataclass
from uuid import UUID

from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.readiness import readiness
from ..domain.structure import ranges_of
from .ports import Begin, Row, TestRows


def load(rows: TestRows, test_id: UUID) -> Row:
    row = rows.one(test_id)
    if row is None:
        raise DomainError("not_found")
    return row


def detail(rows: TestRows, test_id: UUID) -> Row:
    return {
        **load(rows, test_id),
        "studentPdf": rows.student_pdf(test_id),
        "sections": [s | {"ranges": ranges_of(s["questions"])} for s in rows.sections(test_id)],
    }


@dataclass(frozen=True)
class TestQueries:
    begin: Begin

    def all(self, identity: Identity) -> list[Row]:
        with self.begin(identity) as work:
            return work.rows.all()

    def one(self, identity: Identity, test_id: UUID) -> Row:
        with self.begin(identity) as work:
            return {**detail(work.rows, test_id), "ocr": work.rows.ocr(test_id)}

    def readiness(self, identity: Identity, test_id: UUID) -> Row:
        with self.begin(identity) as work:
            found = work.rows.for_readiness(test_id)
            if found is None:
                raise DomainError("not_found")
            blockers = readiness(*found)
            return {"ready": not blockers, "blockers": blockers}
