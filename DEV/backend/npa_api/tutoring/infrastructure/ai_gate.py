"""One test with its approved answers and current explanations, for the AI gate page. Only reads."""

from uuid import UUID

from ...authoring.infrastructure.answer_keys import approved_version
from ...shared.infrastructure.db import Conn
from ..domain.ai_gate import GateQuestion, GateTest
from ..domain.explanations import Explanation, Item
from .explanations import PASSAGE


def read_test(conn: Conn, test_id: UUID) -> GateTest | None:
    test = conn.execute(
        f"select title, {approved_version('tests.id')} as version from tests where id = %s",  # noqa: S608  # a constant
        (test_id,),
    ).fetchone()
    if test is None:
        return None
    # An explanation written for other answers reads as missing, as in app.attempt_review_row.
    found = conn.execute(
        f"""select q.id, q.number, q.question_type, q.prompt, q.options, s.title as section,
                   {PASSAGE} as passage, coalesce(k.answers, '{{}}') as accepted,
                   e.correct, e.options as reasons
            from questions q join sections s on s.id = q.section_id
            left join keys.answer_key_items k on k.question_number = q.number and k.version_id = %s
            left join keys.question_explanations e on e.question_id = q.id and cardinality(k.answers) > 0
              and e.accepted @> k.answers and e.accepted <@ k.answers
            where q.test_id = %s
            order by q.number""",  # noqa: S608  # a constant, no input
        (test["version"], test_id),
    ).fetchall()
    questions = [
        GateQuestion(
            Item(
                r["id"],
                r["number"],
                r["question_type"],
                r["prompt"],
                list(r["options"]),
                list(r["accepted"]),
                r["passage"],
            ),
            r["section"],
            None if r["correct"] is None else Explanation(r["id"], r["correct"], r["reasons"]),
        )
        for r in found
    ]
    return GateTest(test["title"], test["version"] is not None, questions)
