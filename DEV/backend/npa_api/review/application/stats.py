"""Class statistics of an assignment."""

from dataclasses import dataclass
from uuid import UUID

from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.stats import build_stats
from .ports import BeginStats, Row


@dataclass(frozen=True)
class AssignmentStats:
    begin: BeginStats

    def __call__(self, identity: Identity, assignment_id: UUID) -> Row:
        with self.begin(identity) as rows:
            found = rows.class_attempts(assignment_id)
        if found is None:
            raise DomainError("not_found")
        return build_stats(found.questions, found.graded, found.duration_seconds)
