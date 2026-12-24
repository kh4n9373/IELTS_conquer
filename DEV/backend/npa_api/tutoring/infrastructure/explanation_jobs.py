"""Asks for the explanations of a test, which `explain/worker.py` writes. A queued job is not duplicated."""

from uuid import UUID

from ...shared.infrastructure.db import Conn


def queue_explanations(tx: Conn, teacher_id: UUID, test_id: UUID) -> None:
    """Explanations are written once per test, in the background; a queued job is not duplicated."""
    tx.execute(
        "insert into explain_jobs (test_id, teacher_id) values (%s, %s)"
        " on conflict (test_id) where state in ('queued', 'running') do nothing",
        (test_id, teacher_id),
    )


def queue_rewritten_explanations(tx: Conn, teacher_id: UUID, test_id: UUID) -> None:
    """After a key correction. A test that was never assigned has none to rewrite."""
    tx.execute(
        """insert into explain_jobs (test_id, teacher_id)
           select %s, %s where exists (select 1 from assignments where test_id = %s)
           on conflict (test_id) where state in ('queued', 'running') do nothing""",
        (test_id, teacher_id, test_id),
    )


def queue_explanations_as_system(conn: Conn, test_id: UUID) -> None:
    """The same without an identity: a student who reads a review may not write jobs."""
    conn.execute("select app.explain_enqueue(%s)", (test_id,))
