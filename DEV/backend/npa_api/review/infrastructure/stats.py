"""What the class statistics read. Row-level security hides every other teacher's rows."""

from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ports import ClassAttempts
from ..domain.stats import Graded, Item, Question, Save


class PostgresStats:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def class_attempts(self, assignment_id: UUID) -> ClassAttempts | None:
        tx = self.tx
        head = tx.execute(
            "select app.assignment_stats_meta(%s) as meta",
            (assignment_id,),
        ).fetchone()
        if head is None or head["meta"] is None:
            return None
        meta = head["meta"]
        qrows = meta["questions"]
        attempts = tx.execute(
            """select distinct on (a.student_id) a.id, a.student_id, u.display_name, a.started_at,
                      coalesce(a.finalized_at, a.deadline_at) as ended_at,
                      r.id as run_id, r.correct, r.total, r.percent, r.band
               from attempts a join users u on u.id = a.student_id
               join lateral (select * from keys.grading_runs x where x.attempt_id = a.id
                             order by x.run desc limit 1) r on true
               where a.assignment_id = %s and a.status <> 'in_progress'
               order by a.student_id, a.number desc""",
            (assignment_id,),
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
            Question(
                number=q["number"],
                type=q["questionType"],
                prompt=q["prompt"],
                options=list(q["options"]),
                topic=q["title"],  # by passage: keys tie Units to a passage, not to a question (S15)
                explanation=q["explanation"],
                explanation_source=q["source"],
            )
            for q in qrows
        ]
        graded = [
            Graded(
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
                    i["question_number"]: Item(i["given"], i["correct"], list(i["accepted"]))
                    for i in items
                    if i["run_id"] == a["run_id"]
                },
                saves={
                    s["question_number"]: Save(s["saved_at"], s["marked_for_review"])
                    for s in saves
                    if s["attempt_id"] == a["id"]
                },
                causes={c["question_number"]: c["cause"] for c in causes if c["attempt_id"] == a["id"]},
            )
            for a in attempts
        ]
        return ClassAttempts(questions, graded, meta["durationMinutes"] * 60)
