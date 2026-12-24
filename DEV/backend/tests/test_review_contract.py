"""What the review API promises: exact JSON, which error wins, when a student sees the key, transactions.

Every text and answer here is invented."""

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from m3_helpers import StudentRef, make_class_with_students, publish_test
from test_assignment_contract import answer, error
from test_attempt_comments import comment, finished, remove
from test_attempts import enter, item, save, submit_with
from test_error_causes import tag, untag
from test_explain_db import assign, new_key, typed_test
from test_explain_review import active_jobs, explain
from test_key_corrections import KEY, World
from test_release_results import ielts_result

from conftest import Harness, Result
from npa_api.grading.domain import run as grading_run

HANDED_IN, READ = "2026-11-22T05:00:00+00:00", "2026-11-22T07:00:00+00:00"  # hours 2 and 4
DUE = "2026-11-23T04:00:00+00:00"
PENDING = {
    "released": False,
    "status": "submitted",
    "expectedAt": DUE,
    "testTitle": "M3 test",
    "submittedAt": HANDED_IN,
}

QUESTIONS = [
    {"number": 1, "questionType": "multiple_choice", "prompt": "Pick one", "options": ["a1", "b1", "c1"]},
    {"number": 2, "questionType": "tfng", "prompt": "It rains.", "options": []},
    {"number": 3, "questionType": "short_answer", "prompt": "Name it", "options": []},
]
ANSWERS = [
    {"number": 1, "answers": ["B"]},
    {"number": 2, "answers": ["TRUE"]},
    {"number": 3, "answers": ["river", "stream"]},
]


class SameTeacher(World):
    """Another test, class and students of the teacher of `w`."""

    def __init__(self, w: World, count: int = 1, key: dict[int, list[str]] = KEY) -> None:
        self.h, self.teacher_id, self.teacher = w.h, w.teacher_id, w.teacher
        self.test_id = publish_test(w.h, w.teacher, answers=key)
        self.class_id, self.students = make_class_with_students(w.h, w.teacher, count)


def get(w: World, attempt: str, what: str, who: int | None = 0, **later: float) -> Result:
    cookie = w.teacher if who is None else w.students[who].cookie
    with w.h.later(**(later or {"hours": 4})):
        return w.h.call(cookie, "GET", f"/api/attempts/{attempt}/{what}")


def typed(h: Harness, count: int = 1, **extra: Any) -> tuple[str, str, str, list[StudentRef]]:
    """A test with prompts, assigned. Returns the teacher's cookie, test, assignment and students."""
    cookie, tid, _ = typed_test(h, f"rc-{uuid4().hex[:8]}@test.local", QUESTIONS, ANSWERS)
    aid, students = assign(h, cookie, tid, count, mode="exam", **extra)
    return cookie, tid, aid, students


def hand_in(h: Harness, student: StudentRef, aid: str, answers: dict[int, str]) -> str:
    with h.later(hours=2):
        attempt, token = enter(h, student, aid)
        items = [item(n, v, n) for n, v in answers.items()]
        assert save(h, student, attempt, token, *items).status == 200
        assert submit_with(h, student, attempt, token).status == 200
    return attempt


def read(h: Harness, cookie: str, attempt: str, what: str = "review", **later: float) -> Any:
    with h.later(**(later or {"hours": 4})):
        res = h.call(cookie, "GET", f"/api/attempts/{attempt}/{what}")
    assert res.status == 200
    return res.json


def stats(h: Harness, cookie: str, aid: str) -> Any:
    with h.later(hours=4):
        res = h.call(cookie, "GET", f"/api/assignments/{aid}/stats")
    assert res.status == 200
    return res.json


def status_of(h: Harness, attempt: str) -> str:
    return str(h.owner_rows("select status from attempts where id = %s", (attempt,))[0]["status"])


# JSON


def test_result_json(h: Harness) -> None:
    w, attempt = finished(h)
    assert comment(w, attempt, 2, "read again").status == 200 and tag(w, attempt, 2).status == 200
    expected = {
        "released": True,
        "status": "submitted",
        "attemptNumber": 1,
        "maxAttempts": 1,
        "testTitle": "M3 test",
        "submittedAt": HANDED_IN,
        "correct": 1,
        "total": 3,
        "percent": 33.33,
        "isTrial": False,
        "countsForProgress": True,
        "sections": [
            {
                "position": 1,
                "title": "Passage 1",
                "unitsPrimary": [],
                "unitsSecondary": [],
                "correct": 1,
                "total": 3,
            }
        ],
        "items": [
            {"number": 1, "answer": "alpha", "correct": True, "key": ["alpha"]},
            {"number": 2, "answer": "nope", "correct": False, "key": ["beta"]},
            {"number": 3, "answer": None, "correct": False, "key": ["gamma"]},
        ],
        "comments": [{"number": 2, "text": "read again", "updatedAt": READ}],
    }
    for who in (0, None):
        res = get(w, attempt, "result", who)
        assert answer(res) == (200, expected) and list(res.json) == list(expected)
        assert res.headers["cache-control"] == "no-store"
    assert w.correct({2: ["nope"]}).status == 200
    [run] = h.owner_rows(
        "select created_at from keys.grading_runs where attempt_id = %s and run = 2", (attempt,)
    )
    body = get(w, attempt, "result").json
    assert list(body) == [*expected, "scoreUpdatedAt"] and body["correct"] == 2
    assert body["scoreUpdatedAt"] == run["created_at"].isoformat()


def test_band_comes_last_in_a_result_and_with_the_student_in_the_statistics(h: Harness) -> None:
    teacher = World(h).teacher
    s, attempt = ielts_result(h, teacher, "ielts_standard")
    body = read(h, s.students[0].cookie, attempt, "result")
    assert list(body)[-4:] == ["comments", "band", "bandLabel", "bandTableVersion"]
    [aid] = h.owner_rows("select assignment_id as id from attempts where id = %s", (attempt,))
    assert stats(h, teacher, str(aid["id"]))["students"][0]["band"] == "7.0"


def test_review_json(h: Harness) -> None:
    cookie, tid, aid, [student] = typed(h)
    attempt = hand_in(h, student, aid, {1: "a", 2: "NG"})
    explain(h, tid, 1, "why B", {"a": "why not A"})
    with h.later(hours=4):
        path = f"/api/attempts/{attempt}"
        assert h.call(cookie, "PUT", f"{path}/comments/2", {"text": "read again"}).status == 200
        assert h.call(cookie, "PUT", f"{path}/causes/3", {"cause": "time"}).status == 200

    def choice(label: str, text: str, mark: str | None) -> dict[str, Any]:
        return {"label": label, "text": text, "mark": mark}

    one = {
        "number": 1,
        "type": "multiple_choice",
        "sectionTitle": "Bài 1",
        "prompt": "Pick one",
        "options": ["a1", "b1", "c1"],
        "choices": [choice("A", "a1", "wrong"), choice("B", "b1", "key"), choice("C", "c1", None)],
        "answer": "a",
        "correct": False,
        "key": ["B"],
        "explanation": {"correct": "why B", "chosen": "why not A"},
        "explanationState": "ready",
        "comment": None,
        "cause": None,
    }
    two = one | {
        "number": 2,
        "type": "tfng",
        "prompt": "It rains.",
        "options": [],
        "choices": [choice("", "TRUE", "key"), choice("", "FALSE", None), choice("", "NOT GIVEN", "wrong")],
        "answer": "NG",
        "key": ["TRUE"],
        "explanation": None,
        "explanationState": "pending",
        "comment": {"text": "read again", "updatedAt": READ},
    }
    three = two | {
        "number": 3,
        "type": "short_answer",
        "prompt": "Name it",
        "choices": None,
        "answer": None,
        "key": ["river", "stream"],
        "comment": None,
        "cause": "time",
    }
    body = read(h, student.cookie, attempt)
    title = h.owner_rows("select title from tests where id = %s", (tid,))[0]["title"]
    assert body == {"released": True, "testTitle": title, "items": [one, two, three]}
    assert list(body) == ["released", "testTitle", "items"]
    assert [list(i) for i in body["items"]] == [list(one)] * 3
    of_teacher = read(h, cookie, attempt)
    assert of_teacher == body | {"student": {"name": student.email.split("@")[0]}}
    assert list(of_teacher) == ["released", "testTitle", "items", "student"]


def test_pending_json(h: Harness) -> None:
    w = World(h, 2)
    attempt = w.do(w.assign(), {1: "alpha"})
    later = w.assign(releasePolicy="scheduled", releaseAt="2026-11-24T12:00:00+07:00")
    open_one = w.do(later, {1: "alpha"}, submit=False)
    working = PENDING | {
        "status": "in_progress",
        "expectedAt": "2026-11-24T05:00:00+00:00",
        "submittedAt": None,
    }
    for what in ("result", "review"):
        for who, which, body in ((0, attempt, PENDING), (0, open_one, working), (None, open_one, working)):
            res = get(w, which, what, who, hours=2)
            assert answer(res) == (200, body) and list(res.json) == list(PENDING)
            assert res.headers["cache-control"] == "no-store"
    # The system hands it in: only the teacher is told so.
    settled = working | {"status": "submitted", "submittedAt": READ}
    for what in ("result", "review"):
        assert get(w, open_one, what).json == settled
    assert status_of(h, open_one) == "auto_submitted"
    assert get(w, open_one, "result", None).json["status"] == "auto_submitted"


def test_comment_and_cause_json(h: Harness) -> None:
    w, attempt = finished(h)
    audited = h.owner_rows("select count(*) as n from audit_log")
    done = comment(w, attempt, 2, " note ")
    assert answer(done) == (200, {"number": 2, "comment": "note", "updatedAt": READ})
    assert list(done.json) == ["number", "comment", "updatedAt"]
    tagged = tag(w, attempt, 2, "trap")
    assert answer(tagged) == (200, {"number": 2, "cause": "trap"}) and list(tagged.json) == [
        "number",
        "cause",
    ]
    [note] = h.owner_rows("select * from attempt_comments where attempt_id = %s", (attempt,))
    [cause] = h.owner_rows("select * from attempt_error_causes where attempt_id = %s", (attempt,))
    for row in (note, cause):
        assert (row["teacher_id"], row["updated_at"].isoformat()) == (w.teacher_id, READ)
    assert comment(w, attempt, 2, "edited", hours=5).status == 200
    assert tag(w, attempt, 2, "time", hours=5).status == 200
    [note] = h.owner_rows("select * from attempt_comments where attempt_id = %s", (attempt,))
    [cause] = h.owner_rows("select * from attempt_error_causes where attempt_id = %s", (attempt,))
    assert (note["body"], cause["cause"]) == ("edited", "time")
    assert note["updated_at"] == cause["updated_at"] == h.now + timedelta(hours=5)
    for res in (remove(w, attempt, 2), untag(w, attempt, 2)):
        assert answer(res) == (204, None)
    for what in ("result", "review"):
        get(w, attempt, what), get(w, attempt, what, None)
    assert h.owner_rows("select count(*) as n from audit_log") == audited  # none of this is audited


# Which error wins


def test_the_first_failing_check_decides_the_error(h: Harness) -> None:
    """Every request is wrong in all the ways listed after it, too."""
    w = World(h)
    attempt = w.do(w.assign(), {1: "alpha"}, submit=False)
    other, unknown, now = World(h).teacher, str(uuid4()), {"hours": 2.0}

    def writes(which: str, number: int, cookie: str | None = None) -> list[tuple[int, Any]]:
        return [
            answer(comment(w, which, number, "x", cookie, **now)),
            answer(remove(w, which, number, cookie, **now)),
            answer(tag(w, which, number, "trap", cookie, **now)),
            answer(untag(w, which, number, cookie, **now)),
        ]

    assert writes(attempt, 1001, w.students[0].cookie) == [error(403, "forbidden")] * 4
    assert writes(attempt, 1001, other) == [error(400, "invalid_input")] * 4
    assert answer(comment(w, attempt, 999, " ", other, **now)) == error(400, "invalid_input")
    assert answer(tag(w, attempt, 999, "careless", other, **now)) == error(400, "invalid_input")
    assert writes(attempt, 999, other) == writes(unknown, 999) == [error(404, "not_found")] * 4
    assert writes(attempt, 999) == [error(409, "attempt_not_final")] * 4
    assert status_of(h, attempt) == "in_progress"
    with h.later(hours=4):
        assert get(w, attempt, "result").status == 200
    assert writes(attempt, 999) == [error(400, "invalid_input")] * 4
    assert writes(attempt, 1)[2:] == [error(409, "question_correct")] * 2
    for what in ("result", "review"):
        with h.later(hours=4):
            for cookie, which in ((other, attempt), (w.teacher, unknown), (w.students[0].cookie, unknown)):
                res = h.call(cookie, "GET", f"/api/attempts/{which}/{what}")
                assert answer(res) == error(404, "not_found")
            assert h.call(other, "GET", f"/api/attempts/x/{what}").status == 400
    path = f"/api/assignments/{uuid4()}/stats"
    assert answer(h.call(w.teacher, "GET", path)) == error(404, "not_found")
    assert answer(h.call(w.students[0].cookie, "GET", path)) == error(403, "forbidden")


def test_feedback_stays_on_its_own_attempt_and_question(h: Harness) -> None:
    w, attempt = finished(h)
    longer = SameTeacher(w, key={n: ["x"] for n in range(1, 6)})
    other = longer.do(longer.assign(), {1: "x"})
    for write in (comment, tag):
        assert answer(write(w, attempt, 5)) == error(400, "invalid_input")  # only the other test has it
        assert write(w, other, 5).status == 200
        assert write(w, attempt, 2).status == 200 and write(w, other, 2).status == 200
        assert write(w, attempt, 3).status == 200
    assert answer(tag(w, attempt, 1)) == error(409, "question_correct")
    for clear in (remove, untag):
        assert clear(w, attempt, 2).status == 204
    for table in ("attempt_comments", "attempt_error_causes"):
        rows = h.owner_rows(
            f"select attempt_id, question_number as n from {table} where teacher_id = %s", (w.teacher_id,)
        )
        got = {(str(r["attempt_id"]) == attempt, r["n"]) for r in rows}
        assert got == {(True, 3), (False, 2), (False, 5)}


def test_a_cause_is_checked_against_the_marks_of_its_own_attempt(h: Harness) -> None:
    w = World(h, 2)
    aid = w.assign()
    right, wrong = w.do(aid, {1: "alpha"}), w.do(aid, {1: "no"}, who=1)
    assert answer(tag(w, right, 1)) == error(409, "question_correct")
    assert tag(w, wrong, 1).status == 200
    # The name on the review is the one of the student whose attempt it is.
    names = [get(w, a, "review", None).json["student"]["name"] for a in (right, wrong)]
    assert names == [s.email.split("@")[0] for s in w.students]


# Who sees what, and when


@pytest.mark.parametrize(
    ("extra", "hidden", "shown"),
    [
        ({}, {"hours": 25, "microseconds": -1}, {"hours": 25}),  # the due time
        (
            {"releasePolicy": "scheduled", "releaseAt": "2026-11-23T05:00:00Z"},
            {"hours": 26, "microseconds": -1},
            {"hours": 26},
        ),
        ({"maxAttempts": 2}, {"hours": 25, "microseconds": -1}, {"hours": 25}),
    ],
)
def test_result_and_review_open_at_the_same_moment(
    h: Harness, extra: dict[str, Any], hidden: dict[str, float], shown: dict[str, float]
) -> None:
    w = World(h, 2)
    attempt = w.do(w.assign(**extra), {1: "SECRET-GUESS", 2: "beta"})
    assert comment(w, attempt, 1, "SECRET-NOTE").status == 200 and tag(w, attempt, 1, "grammar").status == 200
    for what in ("result", "review"):
        body = get(w, attempt, what, **hidden).json
        assert set(body) == set(PENDING) and body["released"] is False
        teacher = get(w, attempt, what, None, **hidden).json
        assert teacher["released"] is False and teacher["items"][0]["key"] == ["alpha"]
        body = get(w, attempt, what, **shown).json
        assert body["released"] is True and body["items"][0]["key"] == ["alpha"]
        assert get(w, attempt, what, None, **shown).json["released"] is True


def test_practice_opens_at_once(h: Harness) -> None:
    w = World(h, 2)
    attempt = w.do(w.assign(mode="practice", maxAttempts=3), {1: "alpha"})
    for what in ("result", "review"):
        assert get(w, attempt, what, hours=2).json["released"] is True


def test_a_student_removed_from_the_class_still_reads_a_released_attempt(h: Harness) -> None:
    w, attempt = finished(h)
    h.owner_rows("update class_members set removed_at = now() where student_id = %s", (w.students[0].id,))
    for what in ("result", "review"):
        assert get(w, attempt, what).json["released"] is True


def test_the_reader_settles_an_overdue_attempt_and_a_stranger_does_not(h: Harness) -> None:
    """The review is read after the release, so its student sees the key in the same request."""
    w, stranger = World(h), World(h)
    other = stranger.teacher
    stranger.do(stranger.assign(), {})  # has attempts too, but not this one
    acts: list[Callable[[str], Result]] = [
        lambda a: get(w, a, "result"),
        lambda a: get(w, a, "review"),
        lambda a: comment(w, a, 2),
        lambda a: remove(w, a, 2),
        lambda a: tag(w, a, 2),
        lambda a: untag(w, a, 2),
    ]
    for act in acts:
        attempt = w.do(w.assign(), {1: "alpha"}, submit=False)
        with h.later(hours=4):
            for what in ("result", "review"):
                assert h.call(other, "GET", f"/api/attempts/{attempt}/{what}").status == 404
        for write in (comment, tag):
            assert write(w, attempt, 2, cookie=other).status == 404
        for clear in (remove, untag):
            assert clear(w, attempt, 2, cookie=other).status == 404
        assert status_of(h, attempt) == "in_progress"
        res = act(attempt)
        assert res.status in (200, 204) and status_of(h, attempt) == "auto_submitted"
        if res.json and "items" in res.json:
            assert res.json["released"] is True and res.json["items"][0]["key"] == ["alpha"]


def test_when_grading_fails_the_attempt_reads_as_open(
    h: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def failing(*_: Any) -> Any:
        raise ValueError("typed-by-a-student")

    w = World(h)
    attempt = w.do(w.assign(), {1: "alpha"}, submit=False)
    monkeypatch.setattr(grading_run, "grade", failing)
    for what in ("result", "review"):
        for who in (0, None):
            body = PENDING | {"status": "in_progress", "submittedAt": None}
            assert answer(get(w, attempt, what, who)) == (200, body)
    for res in (comment(w, attempt, 2), remove(w, attempt, 2), tag(w, attempt, 2), untag(w, attempt, 2)):
        assert answer(res) == error(409, "attempt_not_final")
    assert "typed-by-a-student" not in caplog.text


# Explanations are asked for again


@pytest.mark.parametrize(("age", "asked"), [({"hours": 1}, False), ({"hours": 1, "microseconds": 1}, True)])
def test_reading_asks_for_missing_explanations_once_an_hour(
    h: Harness, age: dict[str, float], asked: bool
) -> None:
    cookie, tid, aid, [student] = typed(h)
    attempt = hand_in(h, student, aid, {1: "A"})
    h.owner_rows(
        "update explain_jobs set state = 'failed', created_at = %s where test_id = %s",
        (h.now + timedelta(hours=4) - timedelta(**age), tid),
    )
    for reader in (student.cookie, cookie, student.cookie):
        states = {i["explanationState"] for i in read(h, reader, attempt)["items"]}
        assert states == ({"pending"} if asked else {"none"})
        assert active_jobs(h, tid) == asked
    owners = h.owner_rows(
        "select j.teacher_id = t.teacher_id as own from explain_jobs j join tests t on t.id = j.test_id"
        " where j.test_id = %s",
        (tid,),
    )
    assert [r["own"] for r in owners] == [True] * (1 + asked)


def test_nothing_is_asked_for_without_a_reason(h: Harness) -> None:
    cookie, tid, aid, students = typed(h, 2)
    attempt = hand_in(h, students[0], aid, {1: "A"})
    h.owner_rows("delete from explain_jobs where test_id = %s", (tid,))
    assert read(h, students[0].cookie, attempt)["released"] is False
    read(h, students[0].cookie, attempt, "result")
    assert active_jobs(h, tid) == 0  # not before the release
    h.owner_rows("update questions set prompt = '  ' where test_id = %s and number = 1", (tid,))
    for number in (2, 3):
        explain(h, tid, number, "why", {})
    body = read(h, cookie, attempt)
    assert [i["explanationState"] for i in body["items"]] == ["none", "ready", "ready"]
    assert active_jobs(h, tid) == 0  # a question without text cannot be explained
    h.owner_rows("update questions set prompt = 'Pick' where test_id = %s and number = 1", (tid,))
    new_key(h, tid, {1: []})
    assert read(h, cookie, attempt)["items"][0]["explanationState"] == "none"
    assert active_jobs(h, tid) == 0  # nor one without a key
    new_key(h, tid, {1: ["C"]})
    assert read(h, cookie, attempt)["items"][0]["explanationState"] == "pending"
    assert active_jobs(h, tid) == 1


# Transactions

TRACE = re.compile(
    r"(?:set local role |app\.)(npa_\w+|\w+(?=\())|(insert into \w+|delete from \w+|from (?!app)[\w.]+)"
)


@pytest.fixture
def ran(h: Harness, monkeypatch: pytest.MonkeyPatch) -> Callable[[], list[list[str]]]:
    """The transactions since the last call: role (none: the system), what each ran, whether undone."""
    seen: list[list[str]] = []
    real = h.db.app_pool.connection

    @contextmanager
    def recording(*args: Any, **kwargs: Any) -> Iterator[Any]:
        steps: list[str] = []
        seen.append(steps)
        try:
            with real(*args, **kwargs) as conn:
                execute = conn.execute

                def spy(query: Any, *rest: Any, **named: Any) -> Any:
                    if found := [a or b for a, b in TRACE.findall(str(query))]:
                        steps.append(found[0])
                    return execute(query, *rest, **named)

                conn.execute = spy  # type: ignore[method-assign]
                try:
                    yield conn
                finally:
                    del conn.execute
        except Exception:
            steps.append("undone")
            raise

    def taken() -> list[list[str]]:
        out = seen.copy()
        seen.clear()
        return out

    monkeypatch.setattr(h.db.app_pool, "connection", recording)
    return taken


def test_number_order_and_role_of_transactions(h: Harness, ran: Callable[[], list[list[str]]]) -> None:
    row, not_due, feedback = ["attempt_result_row"], ["attempt_lock_for_grading"], ["attempt_feedback"]
    own, check = ["npa_teacher", "from attempts"], ["npa_teacher", "from assignments"]
    cookie, tid, aid, students = typed(h, 2)
    attempt = hand_in(h, students[0], aid, {1: "A"})
    stranger = World(h).teacher
    ran()

    def call(who: str, method: str, path: str, body: Any = None, **later: float) -> list[list[str]]:
        with h.later(**(later or {"hours": 4})):
            h.call(who, method, f"/api/{path}", body)
        first, *rest = ran()
        assert first == ["session_identity"]
        return rest

    at = f"attempts/{attempt}"
    for what in ("result", "review"):
        assert call(stranger, "GET", f"{at}/{what}") == [row]
        assert call(students[0].cookie, "GET", f"{at}/{what}") == [row, not_due, row]  # not released
    assert call(cookie, "GET", f"{at}/result") == [row, not_due, row, feedback]
    # An old job that is still waiting is enough.
    h.owner_rows("update explain_jobs set created_at = %s where test_id = %s", (h.now, tid))
    assert call(cookie, "GET", f"{at}/review") == [row, not_due, row, ["attempt_review_row"], own, feedback]
    h.owner_rows("delete from explain_jobs where test_id = %s", (tid,))
    asks = ["attempt_review_row", "explain_enqueue"]
    late = {"hours": 30.0}
    assert call(students[0].cookie, "GET", f"{at}/result", **late) == [row, not_due, row, feedback]
    assert call(students[0].cookie, "GET", f"{at}/review", **late) == [row, not_due, row, asks, feedback]

    note, cause = {"text": "x"}, {"cause": "trap"}
    for kind, body, table in (
        ("comments", note, "attempt_comments"),
        ("causes", cause, "attempt_error_causes"),
    ):
        marks = ["from keys.grading_runs"] if kind == "causes" else []
        for method, sent, step in (
            ("PUT", body, f"insert into {table}"),
            ("DELETE", None, f"delete from {table}"),
        ):
            [refused] = call(stranger, method, f"{at}/{kind}/1", sent)
            assert refused[:2] == own  # it only read, so it does not matter whether that is undone
            assert call(cookie, method, f"{at}/{kind}/1", sent) == [own, not_due, [*check, *marks, step]]
            assert call(cookie, method, f"{at}/{kind}/9", sent) == [own, not_due, [*check, "undone"]]
    reads = ["assignments", "questions", "attempts", "keys.grading_items", "attempt_answers"]
    assert call(cookie, "GET", f"assignments/{aid}/stats") == [
        ["npa_teacher", *(f"from {table}" for table in [*reads, "attempt_error_causes"])]
    ]


# Statistics


def test_statistics_of_a_seeded_class(h: Harness) -> None:
    """Three students, one of them with two attempts. Checked by hand against the answers below."""
    cookie, tid, aid, students = typed(h, 3, maxAttempts=2)
    students.sort(key=lambda s: str(s.id))  # equal picks are listed in this order
    for student, name in zip(students, ("An", "Binh", "Chi"), strict=True):
        h.owner_rows("update users set display_name = %s where id = %s", (name, student.id))
    explain(h, tid, 1, "why B", {}, "teacher")

    def sit(who: int, start: int, *answers: tuple[int, str, bool, int], submit: int) -> str:
        """Answers are (number, value, flagged, minute saved)."""
        with h.later(hours=2, minutes=start):
            attempt, token = enter(h, students[who], aid)
        for seq, (number, value, flagged, minute) in enumerate(answers, 1):
            with h.later(hours=2, minutes=start + minute):
                sent = item(number, value, seq, flagged)
                assert save(h, students[who], attempt, token, sent).status == 200
        with h.later(hours=2, minutes=start + submit):
            assert submit_with(h, students[who], attempt, token).status == 200
        return attempt

    old = sit(0, 0, (1, "C", True, 1), (2, "FALSE", True, 2), submit=3)
    an = sit(0, 10, (1, "B", False, 1), (2, "true", True, 3), (3, "lake", False, 10), submit=12)
    binh = sit(1, 0, (1, "A", True, 2), (3, "Lake ", False, 5), submit=60)
    chi = sit(2, 0, (1, "A", False, 4), (2, "NG", False, 5), (3, "River", False, 6), submit=20)
    with h.later(hours=4):
        for attempt, number, cause in (
            (old, 1, "spelling"),
            (an, 3, "vocabulary"),
            (binh, 1, "trap"),
            (chi, 1, "trap"),
        ):
            res = h.call(cookie, "PUT", f"/api/attempts/{attempt}/causes/{number}", {"cause": cause})
            assert res.status == 200
    ids = [str(student.id) for student in students]
    expected = {
        "graded": 3,
        "total": 3,
        "durationSeconds": 3600,
        "summary": {
            "mean": 1.0,
            "median": 1,
            "best": {"name": "An", "correct": 2},
            "worst": {"name": "Binh", "correct": 0},
            "avgSeconds": 1840,
            "blank": 1,
            "blankStudents": ["Binh"],
            "passed": 1,
            "allCorrect": 0,
            "allWrong": 0,
            "flagTotal": 2,
            "flagCorrect": 1,
            "strongTopic": {"name": "Bài 1", "percent": 33},
            "weakTopic": {"name": "Bài 1", "percent": 33},
            "topTrap": {"number": 1, "value": "A", "count": 2, "key": ["B"]},
            "outOfTime": [],
            "trapCount": 2,
            "bands": {"strong": 75, "weak": 50},
        },
        "topics": [{"name": "Bài 1", "percent": 33, "avgSeconds": 150, "questions": [1, 2, 3]}],
        "groups": [
            {
                "group": "completion",
                "questions": [3],
                "total": 1,
                "percent": 33,
                "meanCorrect": 0.3,
                "enoughData": False,
            },
            {
                "group": "multiple_choice",
                "questions": [1],
                "total": 1,
                "percent": 33,
                "meanCorrect": 0.3,
                "enoughData": False,
            },
            {
                "group": "tfng",
                "questions": [2],
                "total": 1,
                "percent": 33,
                "meanCorrect": 0.3,
                "enoughData": False,
            },
        ],
        "minGroupQuestions": 5,
        "questions": [
            {
                "number": 1,
                "type": "multiple_choice",
                "topic": "Bài 1",
                "prompt": "Pick one",
                "key": ["B"],
                "percent": 33,
                "correct": 1,
                "avgSeconds": 140,
                "flags": 1,
                "choices": [
                    {"value": "A", "text": "a1", "isKey": False, "students": ["Binh", "Chi"], "count": 2},
                    {"value": "B", "text": "b1", "isKey": True, "students": ["An"], "count": 1},
                    {"value": "C", "text": "c1", "isKey": False, "students": [], "count": 0},
                ],
                "blank": [],
                "trap": {"value": "A", "count": 2},
                "discrimination": "good",
                "explanation": {"text": "why B", "source": "teacher"},
            },
            {
                "number": 2,
                "type": "tfng",
                "topic": "Bài 1",
                "prompt": "It rains.",
                "key": ["TRUE"],
                "percent": 33,
                "correct": 1,
                "avgSeconds": 90,
                "flags": 1,
                "choices": [
                    {"value": "TRUE", "text": "", "isKey": True, "students": ["An"], "count": 1},
                    {"value": "FALSE", "text": "", "isKey": False, "students": [], "count": 0},
                    {"value": "NOT GIVEN", "text": "", "isKey": False, "students": ["Chi"], "count": 1},
                ],
                "blank": ["Binh"],
                "trap": None,
                "discrimination": "good",
                "explanation": None,
            },
            {
                "number": 3,
                "type": "short_answer",
                "topic": "Bài 1",
                "prompt": "Name it",
                "key": ["river", "stream"],
                "percent": 33,
                "correct": 1,
                "avgSeconds": 220,
                "flags": 0,
                "choices": [
                    {"value": "river", "text": "", "isKey": True, "students": ["Chi"], "count": 1},
                    {"value": "lake", "text": "", "isKey": False, "students": ["An", "Binh"], "count": 2},
                ],
                "blank": [],
                "trap": {"value": "lake", "count": 2},
                "discrimination": "flat",
                "explanation": None,
            },
        ],
        "causes": {
            "wrong": 6,
            "tagged": 3,
            "items": [
                {
                    "cause": "trap",
                    "count": 2,
                    "students": [
                        {"id": ids[1], "name": "Binh", "questions": [1]},
                        {"id": ids[2], "name": "Chi", "questions": [1]},
                    ],
                },
                {
                    "cause": "vocabulary",
                    "count": 1,
                    "students": [{"id": ids[0], "name": "An", "questions": [3]}],
                },
            ],
        },
        "students": [
            {
                "id": ids[0],
                "name": "An",
                "attemptId": an,
                "rank": 1,
                "correct": 2,
                "total": 3,
                "percent": 66.67,
                "band": None,
                "seconds": 720,
                "blank": 0,
                "trailingBlank": 0,
                "untagged": 0,
                "topics": [67],
                "groups": [0, 1, 1],
                "mistakes": {"shared": 1, "own": 0, "blank": 0},
                "pace": [[0, 0], [60, 1], [180, 2], [600, 3]],
                "answers": [
                    {
                        "number": 1,
                        "given": "B",
                        "result": "ok",
                        "flagged": False,
                        "seconds": 60,
                        "othersMissed": 2,
                    },
                    {
                        "number": 2,
                        "given": "true",
                        "result": "ok",
                        "flagged": True,
                        "seconds": 120,
                        "othersMissed": 2,
                    },
                    {
                        "number": 3,
                        "given": "lake",
                        "result": "bad",
                        "flagged": False,
                        "seconds": 420,
                        "othersMissed": 1,
                    },
                ],
            },
            {
                "id": ids[2],
                "name": "Chi",
                "attemptId": chi,
                "rank": 2,
                "correct": 1,
                "total": 3,
                "percent": 33.33,
                "band": None,
                "seconds": 1200,
                "blank": 0,
                "trailingBlank": 0,
                "untagged": 1,
                "topics": [33],
                "groups": [1, 0, 0],
                "mistakes": {"shared": 2, "own": 0, "blank": 0},
                "pace": [[0, 0], [240, 1], [300, 2], [360, 3]],
                "answers": [
                    {
                        "number": 1,
                        "given": "A",
                        "result": "bad",
                        "flagged": False,
                        "seconds": 240,
                        "othersMissed": 1,
                    },
                    {
                        "number": 2,
                        "given": "NG",
                        "result": "bad",
                        "flagged": False,
                        "seconds": 60,
                        "othersMissed": 1,
                    },
                    {
                        "number": 3,
                        "given": "River",
                        "result": "ok",
                        "flagged": False,
                        "seconds": 60,
                        "othersMissed": 2,
                    },
                ],
            },
            {
                "id": ids[1],
                "name": "Binh",
                "attemptId": binh,
                "rank": 3,
                "correct": 0,
                "total": 3,
                "percent": 0.0,
                "band": None,
                "seconds": 3600,
                "blank": 1,
                "trailingBlank": 0,
                "untagged": 2,
                "topics": [0],
                "groups": [0, 0, 0],
                "mistakes": {"shared": 2, "own": 0, "blank": 1},
                "pace": [[0, 0], [120, 1], [300, 2]],
                "answers": [
                    {
                        "number": 1,
                        "given": "A",
                        "result": "bad",
                        "flagged": True,
                        "seconds": 120,
                        "othersMissed": 1,
                    },
                    {
                        "number": 2,
                        "given": "",
                        "result": "blank",
                        "flagged": False,
                        "seconds": None,
                        "othersMissed": 1,
                    },
                    {
                        "number": 3,
                        "given": "Lake",
                        "result": "bad",
                        "flagged": False,
                        "seconds": 180,
                        "othersMissed": 1,
                    },
                ],
            },
        ],
    }
    # As text, so the order of the names counts too.
    assert json.dumps(stats(h, cookie, aid)) == json.dumps(expected)


def test_statistics_read_only_their_own_assignment_and_test(h: Harness) -> None:
    w = World(h)
    first, second = w.assign(), w.assign()
    one, two = w.do(first, {1: "alpha"}), w.do(second, {1: "alpha", 2: "beta"})
    other = SameTeacher(w, key={n: ["x"] for n in range(1, 6)})
    third = other.assign()
    three = other.do(third, {5: "x"})
    explain(h, w.test_id, 1, "why alpha", {})
    new_key(h, other.test_id, {1: ["y"]})  # its key has a later version than the one of `w`
    h.owner_rows("update tests set duration_minutes = 45 where id = %s", (other.test_id,))
    for aid, attempt, correct, total in ((first, one, 1, 3), (second, two, 2, 3), (third, three, 1, 5)):
        body = stats(h, w.teacher, aid)
        [student] = body["students"]
        assert (student["attemptId"], student["correct"], body["total"]) == (attempt, correct, total)
        assert body["durationSeconds"] == (2700 if aid == third else 3600)
        assert [q["number"] for q in body["questions"]] == list(range(1, total + 1))
        explained = body["questions"][0]["explanation"]
        assert explained == (None if aid == third else {"text": "why alpha", "source": "ai"})


def test_statistics_hide_an_explanation_when_one_accepted_answer_changes(h: Harness) -> None:
    w = World(h, key={1: ["x", "y"]})
    aid = w.assign()
    explain(h, w.test_id, 1, "why", {})
    for answers, shown in ((["y", "x"], True), (["x"], False), (["x", "y", "z"], False)):
        new_key(h, w.test_id, {1: answers})
        assert (stats(h, w.teacher, aid)["questions"][0]["explanation"] is not None) is shown


def test_statistics_leave_out_an_open_attempt_and_time_one_without_an_end(h: Harness) -> None:
    """States the app never writes: only the query is tested."""
    w = World(h)
    aid = w.assign()
    attempt = w.do(aid, {1: "alpha"})
    h.owner_rows("update attempts set finalized_at = null where id = %s", (attempt,))
    assert stats(h, w.teacher, aid)["students"][0]["seconds"] == 3600  # up to its deadline
    h.owner_rows("update attempts set status = 'in_progress' where id = %s", (attempt,))
    assert stats(h, w.teacher, aid)["graded"] == 0
