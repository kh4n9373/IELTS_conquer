"""S6: correcting a published answer key grades every finished attempt again. Every answer is invented."""

import json
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from m3_helpers import StudentRef, make_class_with_students, publish_test, settle_attempt, sweep_once
from test_attempts import enter, item, save, submit_with
from test_explain_db import assign as assign_new_class
from test_explain_db import typed_test
from test_explain_review import explain, review, states

from conftest import Harness, Result
from npa_api.delivery.application import settling as settle
from npa_api.grading import regrade
from npa_api.routes import test_keys as key_routes
from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure.db import with_identity

KEY = {1: ["alpha"], 2: ["beta"], 3: ["gamma"]}
OPEN, DUE = "2026-11-22T04:00:00Z", "2026-11-23T04:00:00Z"


class World:
    """One published test with its own teacher, class and students."""

    def __init__(self, h: Harness, count: int = 1, key: dict[int, list[str]] = KEY, **test: Any) -> None:
        self.h = h
        email = f"kc-{uuid4().hex[:8]}@test.local"
        self.teacher_id = h.create_user(email, "teacher")
        self.teacher = h.login(email)
        self.test_id = publish_test(h, self.teacher, answers=key, **test)
        self.class_id, self.students = make_class_with_students(h, self.teacher, count)

    def assign(self, **extra: Any) -> str:
        body = {
            "testId": self.test_id,
            "classId": self.class_id,
            "opensAt": OPEN,
            "dueAt": DUE,
            "maxAttempts": 1,
            "mode": "exam",
        } | extra
        res = self.h.call(self.teacher, "POST", "/api/assignments", body)
        assert res.status == 201
        return str(res.json["id"])

    def do(self, aid: str, answers: dict[int, str], who: int = 0, submit: bool = True) -> str:
        student = self.students[who]
        with self.h.later(hours=2):
            attempt, token = enter(self.h, student, aid)
            given = [item(n, v, i) for i, (n, v) in enumerate(answers.items(), 1)]
            assert save(self.h, student, attempt, token, *given).status == 200
            if submit:
                assert submit_with(self.h, student, attempt, token).status == 200
        return attempt

    def correct(self, changes: dict[int, list[str]], base: int = 1, cookie: str | None = None) -> Result:
        body = {"baseVersion": base, "items": [{"number": n, "answers": a} for n, a in changes.items()]}
        with self.h.later(hours=3):
            return self.h.call(
                cookie or self.teacher, "POST", f"/api/tests/{self.test_id}/key/corrections", body
            )

    def history(self, cookie: str | None = None) -> Result:
        return self.h.call(cookie or self.teacher, "GET", f"/api/tests/{self.test_id}/key/history")

    def result(self, attempt: str, who: int | None = 0, **later: float) -> dict[str, Any]:
        cookie = self.teacher if who is None else self.students[who].cookie
        with self.h.later(**(later or {"hours": 4})):
            res = self.h.call(cookie, "GET", f"/api/attempts/{attempt}/result")
        assert res.status == 200
        return dict(res.json)

    def runs(self, attempt: str) -> list[dict[str, Any]]:
        return self.h.owner_rows(
            """select r.*, v.version from keys.grading_runs r
               join keys.answer_key_versions v on v.id = r.key_version_id
               where attempt_id = %s order by run""",
            (attempt,),
        )

    def snapshot(self) -> list[Any]:
        """Every key and grading row of the test, plus the audit log and the explanation jobs."""
        t = (self.test_id,)
        attempts = """select a.id from attempts a join assignments g on g.id = a.assignment_id
                      where g.test_id = %s"""
        return [
            self.h.owner_rows(sql, t)
            for sql in (
                "select * from keys.answer_key_versions where test_id = %s order by version",
                """select i.* from keys.answer_key_items i join keys.answer_key_versions v
                   on v.id = i.version_id where v.test_id = %s order by version, question_number""",
                f"select * from keys.grading_runs where attempt_id in ({attempts}) order by attempt_id, run",
                f"""select i.* from keys.grading_items i join keys.grading_runs r on r.id = i.run_id
                    where r.attempt_id in ({attempts}) order by i.run_id, question_number""",
                "select action, after from audit_log where entity_id = %s::text order by id",
                "select * from explain_jobs where test_id = %s order by id",
            )
        ]


# Correcting


@pytest.mark.parametrize("status", ["published", "archived"])
def test_teacher_corrects_several_answers_at_once(h: Harness, status: str) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "one", 2: "two", 3: "gamma"})
    if status == "archived":
        assert h.call(w.teacher, "POST", f"/api/tests/{w.test_id}/archive").status == 200
    res = w.correct({1: ["one"], 2: ["beta", "two"]})
    assert (res.status, res.json) == (200, {"version": 2, "regraded": 1, "scoreChanged": 1})
    assert w.result(attempt)["correct"] == 3
    key = h.call(w.teacher, "GET", f"/api/tests/{w.test_id}/key").json
    assert key["version"] == 2 and key["approvedAt"] is not None
    assert {i["number"]: i["answers"] for i in key["items"]} == {1: ["one"], 2: ["beta", "two"], 3: ["gamma"]}
    assert all(i["reviewed"] and not i["flagged"] for i in key["items"])


def test_draft_is_refused(h: Harness) -> None:
    w = World(h)
    body = {"title": "D", "sourceType": "self_authored", "testType": "course", "durationMinutes": 60}
    w.test_id = h.call(w.teacher, "POST", "/api/tests", body).json["id"]
    res = w.correct({1: ["x"]})
    assert (res.status, res.json["error"]) == (409, "test_not_published")


def test_old_versions_and_runs_stay_row_for_row(h: Harness) -> None:
    w = World(h)
    w.do(w.assign(), {1: "one"})
    before = w.snapshot()
    assert w.correct({1: ["one"]}).status == 200
    assert w.correct({1: ["uno"]}, base=2).status == 200
    after = w.snapshot()
    for old, new in zip(before[:4], after[:4], strict=True):
        assert [row for row in new if row in old] == old and len(new) == 3 * len(old)


def test_structure_and_draft_key_routes_stay_locked(h: Harness) -> None:
    w = World(h)
    assert w.correct({1: ["one"]}).status == 200
    items = {"items": [{"number": 1, "answers": ["x"]}]}
    section = {"title": "S", "ranges": [{"from": 1, "to": 3, "questionType": "short_answer", "wordLimit": 1}]}
    for method, path, body in [
        ("PUT", "structure", {"sections": [section]}),
        ("PUT", "key/items", items),
        ("POST", "key/review", items),
        ("POST", "key/import", None),
    ]:
        res = h.call(w.teacher, method, f"/api/tests/{w.test_id}/{path}", body)
        assert (res.status, res.json["error"]) == (409, "test_locked"), path


@pytest.mark.parametrize(
    "items",
    [
        [{"number": 1, "answers": []}],
        [{"number": 1, "answers": ["  "]}],
        [{"number": 1, "answers": ["x" * 101]}],
        [{"number": 1, "answers": ["x"]}, {"number": 1, "answers": ["y"]}],
        [{"number": 1, "answers": ["x"]}, {"number": 4, "answers": ["y"]}],
        [],
    ],
)
def test_bad_items_write_nothing(h: Harness, items: list[dict[str, Any]]) -> None:
    w = World(h)
    w.do(w.assign(), {1: "x"})
    before = w.snapshot()
    body = {"baseVersion": 1, "items": items}
    res = h.call(w.teacher, "POST", f"/api/tests/{w.test_id}/key/corrections", body)
    assert (res.status, res.json["error"]) == (400, "invalid_input")
    assert w.snapshot() == before


def test_same_answers_are_refused(h: Harness) -> None:
    w = World(h)
    before = w.snapshot()
    res = w.correct({1: [" alpha "], 2: ["beta"]})
    assert (res.status, res.json["error"]) == (409, "key_unchanged")
    assert w.snapshot() == before


def test_second_correction_from_the_same_version_is_refused(h: Harness) -> None:
    w = World(h)
    assert w.correct({1: ["one"]}).status == 200
    before = w.snapshot()
    res = w.correct({2: ["two"]})
    assert (res.status, res.json["error"]) == (409, "key_changed")
    assert w.snapshot() == before


def test_double_click_creates_one_version(h: Harness) -> None:
    w = World(h)
    out: list[Result] = []
    url = f"/api/tests/{w.test_id}/key/corrections"
    body = {"baseVersion": 1, "items": [{"number": 1, "answers": ["one"]}]}

    # Not w.correct: it moves the shared clock, which two threads must not do at once.
    def click() -> None:
        out.append(h.call(w.teacher, "POST", url, body))

    threads = [threading.Thread(target=click) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sorted(r.status for r in out) == [200, 409]
    assert next(r for r in out if r.status == 409).json["error"] == "key_changed"
    assert len(w.snapshot()[0]) == 2


# Grading again


def test_every_finished_attempt_of_every_assignment_is_graded_again(h: Harness) -> None:
    w = World(h, count=3)
    h.owner_rows("update users set is_trial = true where id = %s", (w.students[2].id,))
    twice, practice = w.assign(maxAttempts=2), w.assign(mode="practice")
    first, second = w.do(twice, {1: "one"}), w.do(twice, {1: "alpha"})
    practiced, trial = w.do(practice, {1: "one"}, who=1), w.do(practice, {1: "one"}, who=2)
    auto = w.do(w.assign(), {1: "one"}, who=1, submit=False)
    with h.later(hours=5):
        assert sweep_once(h.app.state.ctx) == 1
    res = w.correct({1: ["one"]})
    assert res.json == {"version": 2, "regraded": 5, "scoreChanged": 5}
    assert {a: [r["correct"] for r in w.runs(a)] for a in (first, second, practiced, trial, auto)} == {
        first: [0, 1],
        second: [1, 0],
        practiced: [0, 1],
        trial: [0, 1],
        auto: [0, 1],
    }


def test_result_sections_and_stats_use_the_latest_run(h: Harness) -> None:
    w = World(h)
    aid = w.assign()
    attempt = w.do(aid, {1: "one", 2: "beta"})
    w.correct({1: ["one"]})
    body = w.result(attempt)
    assert (body["correct"], body["percent"]) == (2, 66.67)
    assert [(s["correct"], s["total"]) for s in body["sections"]] == [(2, 3)]
    assert body["items"][0] == {"number": 1, "answer": "one", "correct": True, "key": ["one"]}
    stats = h.call(w.teacher, "GET", f"/api/assignments/{aid}/stats").json
    assert (stats["summary"]["mean"], stats["questions"][0]["key"]) == (2, ["one"])


FORTY = {n: [f"a{n}"] for n in range(1, 41)}


@pytest.mark.parametrize("test_type", ["ielts_standard", "course"])
def test_band_follows_the_new_score_and_a_course_test_never_has_one(h: Harness, test_type: str) -> None:
    w = World(h, key=FORTY)
    # The publish check wants three sections for an IELTS test; the type is set after publishing instead.
    h.owner_rows("update tests set test_type = %s where id = %s", (test_type, w.test_id))
    attempt = w.do(w.assign(), {n: f"a{n}" if n <= 29 else "z" for n in range(1, 41)})
    assert w.correct({30: ["z"]}).json["scoreChanged"] == 1
    [changed] = w.history().json["corrections"][0]["attempts"]
    if test_type == "ielts_standard":
        assert w.result(attempt)["band"] == "7.0"
        assert changed["before"] == {"correct": 29, "total": 40, "band": "6.5"}
        assert changed["after"] == {"correct": 30, "total": 40, "band": "7.0"}
    else:
        assert w.result(attempt)["correct"] == 30
        shown = [w.result(attempt), w.result(attempt, who=None), w.history().json]
        assert "band" not in json.dumps(shown).lower()


def test_choose_two_group_is_graded_as_a_whole(h: Harness) -> None:
    w = World(h, key={1: ["A"], 2: ["B"]}, ranges=[(1, 2, "multiple_choice", None)])
    h.owner_rows("update questions set answer_group = 1 where test_id = %s", (w.test_id,))
    attempt = w.do(w.assign(), {1: "C", 2: "A"})
    assert w.result(attempt)["correct"] == 1
    # Only question 2 is corrected, yet C typed at question 1 now fills its slot.
    assert w.correct({2: ["C"]}).json["scoreChanged"] == 1
    assert [i["correct"] for i in w.result(attempt)["items"]] == [True, True]


def test_counts_are_right_at_zero(h: Harness) -> None:
    w = World(h)
    assert w.correct({1: ["one"]}).json == {"version": 2, "regraded": 0, "scoreChanged": 0}
    assert w.snapshot()[5] == []  # never assigned: nothing to explain
    w.do(w.assign(), {2: "beta"})
    assert w.correct({1: ["uno"]}, base=2).json == {"version": 3, "regraded": 1, "scoreChanged": 0}


def test_failure_halfway_changes_nothing(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    w = World(h, count=2)
    aid = w.assign()
    w.do(aid, {1: "one"})
    w.do(aid, {1: "one"}, who=1)
    before = w.snapshot()
    calls = 0
    real = regrade.grade_attempt

    def flaky(data: dict[str, Any]) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("boom")
        return real(data)

    monkeypatch.setattr(regrade, "grade_attempt", flaky)
    try:
        assert w.correct({1: ["one"]}).status == 500
    except RuntimeError as err:  # the test client may raise a server error instead of returning it
        assert str(err) == "boom"
    assert calls == 2 and w.snapshot() == before


def test_open_attempt_waits_and_is_graded_with_the_new_key(h: Harness) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "one"}, submit=False)
    assert w.correct({1: ["one"]}).json["regraded"] == 0
    assert w.runs(attempt) == []
    assert settle_with(h, attempt)
    assert [(r["run"], r["version"], r["correct"]) for r in w.runs(attempt)] == [(1, 2, 1)]
    assert w.history().json["corrections"][0]["regraded"] == 0  # a first grading is not a regrade


# Submitting while the key is corrected. Real connections: the app pool on one side, a thread on the other.


def settle_with(h: Harness, attempt: str) -> bool:
    return settle_attempt(h.app.state.ctx, UUID(attempt), source="student")


def wait_for_lock(h: Harness) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if h.owner_rows(
            "select 1 from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'"
        ):
            return
        time.sleep(0.02)
    raise AssertionError("nobody waited for a lock")


class Background:
    """Runs one call in a thread; `finish` fails if it hung or raised."""

    def __init__(self, work: Callable[[], Any]) -> None:
        self.out: list[Any] = []
        self.thread = threading.Thread(target=lambda: self.out.append(work()), daemon=True)
        self.thread.start()

    def finish(self) -> Any:
        self.thread.join(20)
        assert not self.thread.is_alive() and self.out
        return self.out[0]


def test_submit_first_then_correction(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "one"}, submit=False)
    real = settle.grade_attempt
    jobs: list[Background] = []

    def held(data: dict[str, Any]) -> Any:
        jobs.append(Background(lambda: w.correct({1: ["one"]})))
        wait_for_lock(h)
        return real(data)

    monkeypatch.setattr(settle, "grade_attempt", held)
    assert settle_with(h, attempt)
    assert jobs[0].finish().json == {"version": 2, "regraded": 1, "scoreChanged": 1}
    assert [(r["version"], r["correct"]) for r in w.runs(attempt)] == [(1, 0), (2, 1)]


@pytest.fixture
def during_correction(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Callable[[], None]]]:
    """Work to do inside the correction's transaction, once it holds the test row."""
    work: list[Callable[[], None]] = []
    real = regrade.regrade_test

    def held(*args: Any) -> tuple[int, int]:
        for f in work:
            f()
        return real(*args)

    monkeypatch.setattr(key_routes, "regrade_test", held)
    yield work


def test_correction_first_then_submit(h: Harness, during_correction: list[Callable[[], None]]) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "one"}, submit=False)
    jobs: list[Background] = []

    def submit() -> None:
        jobs.append(Background(lambda: settle_with(h, attempt)))
        wait_for_lock(h)

    during_correction.append(submit)
    assert w.correct({1: ["one"]}).json == {"version": 2, "regraded": 0, "scoreChanged": 0}
    assert jobs[0].finish() is True
    assert [(r["version"], r["correct"]) for r in w.runs(attempt)] == [(2, 1)]


def test_correction_does_not_wait_for_a_full_pool_of_submits(
    h: Harness, during_correction: list[Callable[[], None]]
) -> None:
    """Submits blocked on the test row may hold every other connection; the correction needs no new one."""
    w = World(h, count=4)
    aid = w.assign()
    open_ones = [w.do(aid, {1: "one"}, who=i, submit=False) for i in range(4)]
    jobs: list[Background] = []

    def submit_all() -> None:
        jobs.extend(Background(lambda a=a: settle_with(h, a)) for a in open_ones)
        wait_for_lock(h)
        time.sleep(0.3)

    during_correction.append(submit_all)
    started = time.monotonic()
    assert w.correct({1: ["one"]}).status == 200
    assert time.monotonic() - started < 10
    assert all(j.finish() for j in jobs)
    assert all(w.runs(a)[-1]["version"] == 2 for a in open_ones)


MCQ2 = [
    {"number": n, "questionType": "multiple_choice", "prompt": f"Pick {n}", "options": ["a", "b", "c"]}
    for n in (1, 2)
]
MCQ2_KEY = [{"number": 1, "answers": ["B"]}, {"number": 2, "answers": ["A"]}]


def explained(h: Harness, name: str) -> tuple[str, str, StudentRef, str]:
    """A released practice attempt on a typed test. Returns (teacher, test, student, attempt)."""
    teacher, tid, _ = typed_test(h, f"{name}@test.local", MCQ2, MCQ2_KEY)
    asg, [student] = assign_new_class(h, teacher, tid)
    with h.later(hours=2):
        attempt, token = enter(h, student, asg)
        assert save(h, student, attempt, token, item(1, "C", 1)).status == 200
        assert submit_with(h, student, attempt, token).status == 200
    h.owner_rows("delete from explain_jobs where test_id = %s", (tid,))
    return teacher, tid, student, attempt


def correct_first(h: Harness, teacher: str, tid: str, answer: str) -> Result:
    body = {"baseVersion": 1, "items": [{"number": 1, "answers": [answer]}]}
    return h.call(teacher, "POST", f"/api/tests/{tid}/key/corrections", body)


def test_review_opened_during_a_correction_does_not_deadlock(
    h: Harness, during_correction: list[Callable[[], None]]
) -> None:
    """#80: queueing explanations took explain_jobs before tests, the other way round from a correction."""
    teacher, tid, student, attempt = explained(h, "kc-dead")
    jobs: list[Background] = []

    def open_review() -> None:
        jobs.append(Background(lambda: review(h, student, attempt)))
        wait_for_lock(h)

    during_correction.append(open_review)
    assert correct_first(h, teacher, tid, "C").status == 200
    assert jobs[0].finish()["released"] is True
    states_now = h.owner_rows("select state from explain_jobs where test_id = %s", (tid,))
    assert [j["state"] for j in states_now] == ["queued"]


# Who may, and what shows


def test_strangers_are_refused(h: Harness) -> None:
    w, other = World(h), World(h)
    for res in (w.correct({1: ["one"]}, cookie=other.teacher), w.history(other.teacher)):
        assert res.status == 404
    student = w.students[0].cookie
    for res in (w.correct({1: ["one"]}, cookie=student), w.history(student)):
        assert res.status == 403


def test_store_function_checks_owner_state_and_key(h: Harness) -> None:
    w, other = World(h, count=2), World(h)
    aid = w.assign()
    done, still_open = w.do(aid, {1: "one"}), w.do(aid, {1: "one"}, who=1, submit=False)
    v1 = w.runs(done)[0]["key_version_id"]

    def store(owner: World, attempt: str, version: Any) -> None:
        me = Identity(owner.teacher_id, "teacher", owner.teacher_id)
        run = {
            "keyVersionId": str(version),
            "rulesVersion": "standard-1",
            "testType": "course",
            "correct": 3,
            "total": 3,
            "percent": 100,
        }
        with with_identity(h.db.app_pool, me) as tx:
            tx.execute(
                "select app.attempt_store_regrade(%s, true, %s::jsonb, '[]'::jsonb)",
                (attempt, json.dumps(run)),
            )

    for owner, attempt, version, code in [
        (other, done, v1, "not_found"),
        (w, still_open, v1, "attempt_open"),
        (w, done, other.snapshot()[0][0]["id"], "stale_key"),
    ]:
        with pytest.raises(psycopg.errors.RaiseException, match=code):
            store(owner, attempt, version)
    assert w.correct({1: ["one"]}).status == 200
    with pytest.raises(psycopg.errors.RaiseException, match="stale_key"):
        store(w, done, v1)
    assert len(w.runs(done)) == 2 and w.runs(still_open) == []


def test_audit_has_numbers_and_counts_but_no_answers(h: Harness) -> None:
    w = World(h)
    w.do(w.assign(), {1: "secretnew"})
    w.correct({1: ["secretnew"], 2: ["beta"], 3: ["othernew"]})
    [row] = h.owner_rows(
        "select actor_id, before, after from audit_log where action = 'key.correct' and entity_id = %s",
        (w.test_id,),
    )
    assert row["actor_id"] == w.teacher_id and row["before"] is None
    assert row["after"] == {
        "questions": [1, 3],
        "count": 2,
        "fromVersion": 1,
        "toVersion": 2,
        "regraded": 1,
        "scoreChanged": 1,
    }


def test_unreleased_result_reveals_nothing(h: Harness) -> None:
    w = World(h, count=2)
    attempt = w.do(w.assign(), {1: "one"})  # the second student has not started, so nothing is released
    before = w.result(attempt)
    assert before["released"] is False and "correct" not in before
    assert w.correct({1: ["one"]}).json["scoreChanged"] == 1
    assert w.result(attempt) == before
    # Once released the student sees the right score, and no line: they never saw another one.
    released = w.result(attempt, days=2)
    assert released["correct"] == 1 and "scoreUpdatedAt" not in released


def test_released_score_that_changed_says_when(h: Harness) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "one"})
    assert "scoreUpdatedAt" not in w.result(attempt)
    w.correct({1: ["one"]})
    [_, run] = w.runs(attempt)
    body = w.result(attempt)
    assert (body["correct"], body["scoreUpdatedAt"]) == (1, run["created_at"].isoformat())
    # A later correction that leaves the score alone keeps the date of the change.
    w.correct({2: ["two"]}, base=2)
    assert w.result(attempt)["scoreUpdatedAt"] == body["scoreUpdatedAt"]


def test_unchanged_score_has_no_update_line(h: Harness) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {2: "beta"})
    w.correct({1: ["one"]})
    assert "scoreUpdatedAt" not in w.result(attempt)


def test_history_lists_each_correction_with_old_and_new_scores(h: Harness) -> None:
    w = World(h, count=2)
    empty = w.history().json
    assert empty == {"version": 1, "submittedAttempts": 0, "corrections": []}
    aid = w.assign(maxAttempts=2)
    first, second = w.do(aid, {1: "one"}), w.do(aid, {1: "one", 2: "beta"})
    w.do(aid, {3: "gamma"}, who=1)
    w.correct({1: ["one"], 2: ["beta"]})
    w.correct({3: ["three"]}, base=2)
    body = w.history().json
    assert (body["version"], body["submittedAttempts"]) == (3, 3)
    oldest = body["corrections"][1]
    counted = [(c["version"], c["questions"], c["regraded"], c["scoreChanged"]) for c in body["corrections"]]
    assert counted == [(3, [3], 3, 1), (2, [1], 3, 2)]
    assert oldest["approvedAt"].startswith("2026-11-22T06:00:00")
    name = w.students[0].email.split("@")[0]
    assert oldest["attempts"] == [
        {
            "attemptId": attempt,
            "studentName": name,
            "assignmentId": aid,
            "assignmentTitle": "M3 test · M3 class",
            "assignmentOpensAt": OPEN,
            "attemptNumber": number,
            "before": {"correct": was, "total": 3},
            "after": {"correct": was + 1, "total": 3},
        }
        for attempt, number, was in ((first, 1, 0), (second, 2, 1))
    ]


def test_corrected_question_loses_its_explanation_and_is_queued(h: Harness) -> None:
    teacher, tid, student, attempt = explained(h, "kc-explain")
    for number in (1, 2):
        explain(h, tid, number, f"why {number}", {})
    assert states(review(h, student, attempt)) == ["ready", "ready"]
    assert correct_first(h, teacher, tid, "C").status == 200
    assert states(review(h, student, attempt)) == ["pending", "ready"]
    jobs = h.owner_rows("select state from explain_jobs where test_id = %s", (tid,))
    assert [j["state"] for j in jobs] == ["queued"]
