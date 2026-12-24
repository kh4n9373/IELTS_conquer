"""Class statistics of an assignment. Moves to `review` in #106."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter

from ..core.http import CtxDep, GuardedRoute, IdentityDep, access, not_found
from ..grading import stats
from ..shared.domain.identity import Role
from ..shared.infrastructure.db import with_identity

router = APIRouter(route_class=GuardedRoute)
TEACHER: tuple[Role, ...] = ("teacher",)


@router.get("/api/assignments/{id}/stats")
@access(TEACHER)
def assignment_stats(id: UUID, ctx: CtxDep, identity: IdentityDep) -> Any:
    """Class statistics from each student's latest graded attempt."""
    with with_identity(ctx.pool, identity) as tx:
        head = tx.execute(
            """select g.test_id, t.duration_minutes from assignments g join tests t on t.id = g.test_id
               where g.id = %s""",
            (id,),
        ).fetchone()
        if head is None:
            raise not_found()
        qrows = tx.execute(
            """select q.number, q.question_type, q.prompt, q.options, s.title,
                      e.correct as explanation, e.source
               from questions q join sections s on s.id = q.section_id
               left join keys.answer_key_items k on k.question_number = q.number
                 and k.version_id = (select v.id from keys.answer_key_versions v
                                     where v.test_id = q.test_id and v.approved_at is not null
                                     order by v.version desc limit 1)
               -- Only text written for the current key, as in app.attempt_review_row.
               left join keys.question_explanations e on e.question_id = q.id
                 and e.accepted @> k.answers and e.accepted <@ k.answers
               where q.test_id = %s order by q.number""",
            (head["test_id"],),
        ).fetchall()
        attempts = tx.execute(
            """select distinct on (a.student_id) a.id, a.student_id, u.display_name, a.started_at,
                      coalesce(a.finalized_at, a.deadline_at) as ended_at,
                      r.id as run_id, r.correct, r.total, r.percent, r.band
               from attempts a join users u on u.id = a.student_id
               join lateral (select * from keys.grading_runs x where x.attempt_id = a.id
                             order by x.run desc limit 1) r on true
               where a.assignment_id = %s and a.status <> 'in_progress'
               order by a.student_id, a.number desc""",
            (id,),
        ).fetchall()
        runs = [a["run_id"] for a in attempts]
        ids = [a["id"] for a in attempts]
        items = tx.execute(
            """select run_id, question_number, given, correct, accepted from keys.grading_items
               where run_id = any(%s)""",
            (runs,),
        ).fetchall()
        saves = tx.execute(
            """select attempt_id, question_number, saved_at, marked_for_review from attempt_answers
               where attempt_id = any(%s)""",
            (ids,),
        ).fetchall()
        causes = tx.execute(
            "select attempt_id, question_number, cause from attempt_error_causes where attempt_id = any(%s)",
            (ids,),
        ).fetchall()
    questions = [
        stats.Question(
            number=q["number"],
            type=q["question_type"],
            prompt=q["prompt"],
            options=list(q["options"]),
            topic=q["title"],  # by passage: keys tie Units to a passage, not to a question (S15)
            explanation=q["explanation"],
            explanation_source=q["source"],
        )
        for q in qrows
    ]
    graded = [
        stats.Graded(
            student_id=str(a["student_id"]),
            name=a["display_name"],
            attempt_id=str(a["id"]),
            started_at=a["started_at"],
            ended_at=a["ended_at"],
            correct=a["correct"],
            total=a["total"],
            percent=float(a["percent"]),
            band=a["band"],
            items={
                i["question_number"]: stats.Item(i["given"], i["correct"], list(i["accepted"]))
                for i in items
                if i["run_id"] == a["run_id"]
            },
            saves={
                s["question_number"]: stats.Save(s["saved_at"], s["marked_for_review"])
                for s in saves
                if s["attempt_id"] == a["id"]
            },
            causes={c["question_number"]: c["cause"] for c in causes if c["attempt_id"] == a["id"]},
        )
        for a in attempts
    ]
    return stats.build_stats(questions, graded, head["duration_minutes"] * 60)
