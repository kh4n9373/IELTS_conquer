"""Connects the use cases to the real database and to each other. The only place that knows both sides."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial

from .core.storage import FileStore
from .delivery.api.assignments import AssignmentUseCases
from .delivery.api.attempts import AttemptUseCases
from .delivery.application.assignment_queries import AssignmentQueries
from .delivery.application.assignments import CancelAssignment, CreateAssignment, UpdateAssignment
from .delivery.application.attempts import (
    AttemptQueries,
    ClaimAttempt,
    SaveAnswers,
    StartAttempt,
    SubmitAttempt,
)
from .delivery.application.ports import AttemptStore, SettlingWork, Work
from .delivery.application.settling import SettleAttempts
from .delivery.infrastructure.assignment_rows import PostgresAssignmentRows
from .delivery.infrastructure.assignments import PostgresAssignments
from .delivery.infrastructure.attempts import PostgresAttempts
from .delivery.infrastructure.settling import PostgresSettling
from .shared.domain.clock import Clock
from .shared.domain.identity import Identity
from .shared.infrastructure.db import Pool, domain_errors, with_identity, write_audit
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


def attempt_use_cases(pool: Pool, now: Clock, store: FileStore | None) -> AttemptUseCases:
    @contextmanager
    def begin(identity: Identity) -> Iterator[AttemptStore]:
        with with_identity(pool, identity) as tx, domain_errors():
            yield PostgresAttempts(tx)

    @contextmanager
    def begin_settling() -> Iterator[SettlingWork]:
        with pool.connection() as conn:
            yield PostgresSettling(conn)

    settling = SettleAttempts(begin_settling, now)
    return AttemptUseCases(
        start=StartAttempt(begin, now),
        claim=ClaimAttempt(begin, now, settling),
        save=SaveAnswers(begin, now, settling),
        submit=SubmitAttempt(begin, settling),
        queries=AttemptQueries(begin, now, settling, store.signed_url if store else None),
        settling=settling,
    )
