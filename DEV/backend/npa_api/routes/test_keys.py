"""Corrections of a published key and their history. The draft key is in `authoring/api/answer_keys.py`."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from ..authoring.api.answer_keys import KeyItems, typed_answers
from ..authoring.api.tests import TEACHER
from ..authoring.application.tests import lock_test
from ..authoring.domain.answer_key import require_questions
from ..authoring.infrastructure.answer_keys import PostgresAnswerKeys
from ..authoring.infrastructure.tests import PostgresTests
from ..core.http import CtxDep
from ..grading.regrade import key_history, regrade_test
from ..shared.api.http import GuardedRoute, HttpError, IdentityDep, access, not_found
from ..shared.application.fields import Body
from ..shared.infrastructure.db import with_identity, write_audit

router = APIRouter(route_class=GuardedRoute)


class CorrectionBody(Body):
    baseVersion: Annotated[int, Field(ge=1)]  # noqa: N815
    items: KeyItems


@router.post("/api/tests/{id}/key/corrections")
@access(TEACHER)
def correct_key(id: UUID, body: CorrectionBody, ctx: CtxDep, identity: IdentityDep) -> Any:
    """A new approved key version, and every finished attempt graded with it, all or nothing."""
    items = typed_answers(body.items)
    # The second connection is taken before any lock: submits waiting for the test row hold connections,
    # so asking the pool for one later could wait forever.
    with ctx.pool.connection() as plain, with_identity(ctx.pool, identity) as tx:
        test = lock_test(PostgresTests(tx), id)
        if test.status == "draft":
            raise HttpError(409, "test_not_published")
        require_questions(items, PostgresTests(tx).shapes(id))
        current = PostgresAnswerKeys(tx).latest_version(id)
        assert current is not None  # noqa: S101  # a published test has an approved key
        if current.version != body.baseVersion:
            raise HttpError(409, "key_changed")
        stored = {n: a.answers for n, a in PostgresAnswerKeys(tx).answers(current.id).items()}
        changes = {n: answers for n, answers in items.items() if stored.get(n) != answers}
        if not changes:
            raise HttpError(409, "key_unchanged")
        numbers = sorted(changes)
        version = tx.execute(
            """insert into keys.answer_key_versions (test_id, teacher_id, version)
               values (%s, %s, %s) returning id, version""",
            (id, test.teacher_id, current.version + 1),
        ).fetchone()
        assert version is not None  # noqa: S101
        tx.execute(
            """insert into keys.answer_key_items (version_id, teacher_id, question_number, answers, origin,
                 flagged, note, source_page, source_bbox, reviewed_at, reviewed_by)
               select %s, teacher_id, question_number, answers, origin,
                 flagged, note, source_page, source_bbox, reviewed_at, reviewed_by
               from keys.answer_key_items where version_id = %s""",
            (version["id"], current.id),
        )
        PostgresAnswerKeys(tx).upsert(version["id"], changes, "manual")
        tx.execute(
            """update keys.answer_key_items set reviewed_at = %s, reviewed_by = %s, flagged = false
               where version_id = %s and question_number = any(%s)""",
            (ctx.now(), identity.user_id, version["id"], numbers),
        )
        # Approval comes last: it freezes the version.
        tx.execute(
            "update keys.answer_key_versions set approved_at = %s, approved_by = %s where id = %s",
            (ctx.now(), identity.user_id, version["id"]),
        )
        regraded, changed = regrade_test(tx, plain, id, version["id"], ctx.now())
        # Explanations of the corrected questions are rewritten in the background.
        tx.execute(
            """insert into explain_jobs (test_id, teacher_id)
               select %s, %s where exists (select 1 from assignments where test_id = %s)
               on conflict (test_id) where state in ('queued', 'running') do nothing""",
            (id, identity.user_id, id),
        )
        # Numbers and counts only: admins can read the audit log but must not see answers.
        write_audit(
            tx,
            action="key.correct",
            entity="test",
            entity_id=id,
            after={
                "questions": numbers,
                "count": len(numbers),
                "fromVersion": current.version,
                "toVersion": version["version"],
                "regraded": regraded,
                "scoreChanged": changed,
            },
        )
    return {"version": version["version"], "regraded": regraded, "scoreChanged": changed}


@router.get("/api/tests/{id}/key/history")
@access(TEACHER)
def get_key_history(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    with with_identity(ctx.pool, identity) as tx:
        # A correction holds this row for update, so the parts below describe the same moment.
        if tx.execute("select 1 from tests where id = %s for share", (id,)).fetchone() is None:
            raise not_found()
        return key_history(tx, id)
