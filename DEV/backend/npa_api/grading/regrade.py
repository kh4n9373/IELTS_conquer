"""Grades finished attempts again after a key correction, and reads back what each correction changed."""

from datetime import datetime
from typing import Any
from uuid import UUID

from ..delivery.domain.attempt import grace_cutoff
from ..delivery.domain.release import facts_of, is_released
from ..delivery.infrastructure.settling import run_json, sheet_of
from ..shared.infrastructure.db import Conn
from .domain.run import grade_attempt


def regrade_test(tx: Conn, plain: Conn, test_id: UUID, version_id: UUID, now: datetime) -> tuple[int, int]:
    """Adds one run per finished attempt of the test. Returns (attempts graded, scores changed).

    The caller holds the test row for update and has approved `version_id`. Open attempts are neither
    read nor locked: they wait for that row and are graded with the new key when handed in.
    `plain` is a connection without an identity, the only role that may read release facts.
    """
    test = tx.execute("select test_type, grading_rules from tests where id = %s", (test_id,)).fetchone()
    assert test is not None  # noqa: S101
    questions = tx.execute(
        """select q.number, q.question_type as type, q.word_limit as "wordLimit", q.answer_group as "group",
                  coalesce(k.answers, '{}') as accepted
           from questions q
           left join keys.answer_key_items k on k.version_id = %s and k.question_number = q.number
           where q.test_id = %s order by q.number""",
        (version_id, test_id),
    ).fetchall()
    attempts = tx.execute(
        """select a.id, coalesce((select jsonb_agg(jsonb_build_object('number', x.question_number,
                                                                     'value', x.value))
                                  from attempt_answers x where x.attempt_id = a.id), '[]') as answers
           from attempts a join assignments g on g.id = a.assignment_id
           where g.test_id = %s and a.status <> 'in_progress' order by a.id""",
        (test_id,),
    ).fetchall()
    facts = plain.execute(
        "select app.attempt_result_row(id, %s) as row from unnest(%s::uuid[]) as id",
        (grace_cutoff(now), [a["id"] for a in attempts]),
    ).fetchall()
    released = {f["row"]["attemptId"]: is_released(facts_of(f["row"]), now) for f in facts}
    changed = 0
    for a in attempts:
        sheet = sheet_of(
            {
                "keyVersionId": str(version_id),
                "rules": test["grading_rules"],
                "testType": test["test_type"],
                "questions": questions,
                "answers": a["answers"],
            }
        )
        run, items = run_json(sheet, grade_attempt(sheet))
        stored = tx.execute(
            "select app.attempt_store_regrade(%s, %s, %s::jsonb, %s::jsonb) as changed",
            (a["id"], released[str(a["id"])], run, items),
        ).fetchone()
        assert stored is not None  # noqa: S101
        changed += stored["changed"]
    return len(attempts), changed


def _score(row: dict[str, Any], prefix: str) -> dict[str, Any]:
    out = {"correct": row[f"{prefix}_correct"], "total": row[f"{prefix}_total"]}
    if row[f"{prefix}_band"] is not None:  # key absent, never null, for tests without a band
        out["band"] = row[f"{prefix}_band"]
    return out


def key_history(tx: Conn, test_id: UUID) -> dict[str, Any]:
    """Every correction of the test, newest first, derived from key versions and grading runs."""
    head = tx.execute(
        """select (select max(version) from keys.answer_key_versions
                   where test_id = %(t)s and approved_at is not null) as version,
                  (select count(*) from attempts a join assignments g on g.id = a.assignment_id
                   where g.test_id = %(t)s and a.status <> 'in_progress') as "submittedAttempts" """,
        {"t": test_id},
    ).fetchone()
    assert head is not None  # noqa: S101
    versions = tx.execute(
        """select v.id, v.version, v.approved_at as "approvedAt",
                  array(select n.question_number from keys.answer_key_items n
                        join keys.answer_key_items o on o.version_id = p.id
                          and o.question_number = n.question_number
                        where n.version_id = v.id and n.answers <> o.answers
                        order by n.question_number) as questions
           from keys.answer_key_versions v
           join keys.answer_key_versions p on p.test_id = v.test_id and p.version = v.version - 1
           where v.test_id = %s and v.approved_at is not null order by v.version desc""",
        (test_id,),
    ).fetchall()
    # A regrade is a run whose key differs from the run before it: a first submission has no run before.
    runs = tx.execute(
        """select r.key_version_id, a.id as "attemptId", u.display_name as "studentName",
                  g.id as "assignmentId", t.title || ' · ' || c.name as "assignmentTitle",
                  g.opens_at as "assignmentOpensAt", a.number as "attemptNumber",
                  p.correct as old_correct, p.total as old_total, p.band as old_band,
                  r.correct as new_correct, r.total as new_total, r.band as new_band
           from keys.grading_runs r
           join keys.grading_runs p on p.attempt_id = r.attempt_id and p.run = r.run - 1
             and p.key_version_id <> r.key_version_id
           join attempts a on a.id = r.attempt_id
           join assignments g on g.id = a.assignment_id
           join tests t on t.id = g.test_id
           join classes c on c.id = g.class_id
           join users u on u.id = a.student_id
           where g.test_id = %s
           order by u.display_name, u.id, g.opens_at, g.id, a.number""",
        (test_id,),
    ).fetchall()
    corrections = []
    for v in versions:
        own = [r for r in runs if r["key_version_id"] == v["id"]]
        attempts = [
            {k: value for k, value in r.items() if k != "key_version_id" and k[:4] not in ("old_", "new_")}
            | {"before": _score(r, "old"), "after": _score(r, "new")}
            for r in own
            if r["old_correct"] != r["new_correct"]
        ]
        corrections.append(
            {k: value for k, value in v.items() if k != "id"}
            | {"regraded": len(own), "scoreChanged": len(attempts), "attempts": attempts}
        )
    return head | {"corrections": corrections}
