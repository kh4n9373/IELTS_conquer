"""Connects the use cases to the real database and to each other. The only place that knows both sides."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial

from .delivery.api.assignments import AssignmentUseCases
from .delivery.application.assignment_queries import AssignmentQueries
from .delivery.application.assignments import CancelAssignment, CreateAssignment, UpdateAssignment
from .delivery.application.ports import Work
from .delivery.infrastructure.assignment_rows import PostgresAssignmentRows
from .delivery.infrastructure.assignments import PostgresAssignments
from .shared.domain.clock import Clock
from .shared.domain.identity import Identity
from .shared.infrastructure.db import Pool, with_identity, write_audit
from .tutoring.infrastructure.explanation_jobs import queue_explanations


def assignment_use_cases(pool: Pool, now: Clock) -> AssignmentUseCases:
    @contextmanager
    def begin(identity: Identity) -> Iterator[Work]:
        with with_identity(pool, identity) as tx:
            yield Work(
                assignments=PostgresAssignments(tx, identity),
                rows=PostgresAssignmentRows(tx),
                request_explanations=partial(queue_explanations, tx, identity.user_id),
                audit=partial(write_audit, tx),
            )

    return AssignmentUseCases(
        create=CreateAssignment(begin, now),
        update=UpdateAssignment(begin, now),
        cancel=CancelAssignment(begin, now),
        queries=AssignmentQueries(begin, now),
    )
