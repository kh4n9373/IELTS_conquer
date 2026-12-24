"""What correcting a published answer key (Sửa đáp án) and grading again (Chấm lại) promise."""

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from time import monotonic, sleep
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
import test_authoring_contract as authoring
from fastapi.testclient import TestClient
from m3_helpers import sweep_once
from test_answer_key_contract import add_key, new_test
from test_assignment_contract import answer, error
from test_attempts import enter, item, save, submit_with
from test_authoring_contract import Json, items, steps
from test_files_contract import set_status
from test_key_corrections import KEY, OPEN, Background, World, explained
from test_review_contract import SameTeacher

from conftest import Harness, Result


@pytest.fixture(scope="module", autouse=True)
def locks_time_out(h: Harness) -> None:
    """A deadlock or an endless wait becomes a failed request, never a test run that hangs."""
    h.owner_rows(f"alter database {h.db.name} set lock_timeout = '15s'")
    h.db.app_pool.drain()  # the setting counts for new connections only


def request(h: Harness, cookie: str, method: str, url: str, body: Any = None) -> Result:
    """With a client of its own, so threads do not share one."""
    client = TestClient(h.app, raise_server_exceptions=False)
    res = client.request(method, url, json=body, headers={"cookie": cookie})
    return Result(res.status_code, res.json() if res.content else None, res.headers)


def body_of(changes: dict[int, list[str]], base: int = 1) -> Json:
    return {"baseVersion": base, "items": [{"number": n, "answers": a} for n, a in changes.items()]}


def correct(h: Harness, cookie: str, tid: str, changes: dict[int, list[str]], base: int = 1) -> Result:
    return request(h, cookie, "POST", f"/api/tests/{tid}/key/corrections", body_of(changes, base))


def fix(w: World, changes: dict[int, list[str]], base: int = 1) -> Result:
    return correct(w.h, w.teacher, w.test_id, changes, base)


def everything(w: World) -> list[Any]:
    """The rows of the test that a correction adds to, then the ones it must leave alone."""
    attempts = """select a.id from attempts a join assignments g on g.id = a.assignment_id
                  where g.test_id = %s"""
    return [
        *w.snapshot(),
        w.h.owner_rows("select * from tests where id = %s", (w.test_id,)),
        w.h.owner_rows("select * from questions where test_id = %s order by number", (w.test_id,)),
        *(
            w.h.owner_rows(f"select * from {t} where {c} in ({attempts}) order by 1, 2, 3", (w.test_id,))
            for t, c in [
                ("attempts", "id"),
                ("attempt_answers", "attempt_id"),
                ("attempt_comments", "attempt_id"),
                ("attempt_error_causes", "attempt_id"),
            ]
        ),
    ]


# ---- which error wins ----


def test_which_error_wins(h: Harness) -> None:
    w, stranger = World(h), World(h)
    w.do(w.assign(), {1: "one"})
    twice = body_of({1: ["x"]}) | {"items": [{"number": 1, "answers": ["x"]}] * 2}
    url = f"/api/tests/{uuid4()}/key/corrections"
    for bad in (
        {},
        {"items": body_of({1: ["x"]})["items"]},
        body_of({1: ["x"]}, base=0),
        body_of({1: ["x"]}) | {"baseVersion": "1"},
        body_of({}),
        body_of({0: ["x"]}),
        body_of({201: ["x"]}),
        body_of({1: []}),
        body_of({1: ["x", " "]}),
        body_of({1: ["a\x00b"]}),
        twice,
    ):
        assert answer(request(h, w.teacher, "POST", url, bad)) == error(400, "invalid_input"), bad

    # Every later reason to refuse is there as well: question 9, version 7, nothing changed.
    before = everything(w)
    wrong = {1: ["alpha"], 9: ["x"]}
    assert answer(correct(h, stranger.teacher, w.test_id, wrong, 7)) == error(404, "not_found")
    set_status(h, w.test_id, "draft")
    assert answer(fix(w, wrong, 7)) == error(409, "test_not_published")
    set_status(h, w.test_id, "published")
    assert answer(fix(w, wrong, 7)) == error(400, "invalid_input")
    assert answer(fix(w, {1: ["alpha"]}, 7)) == error(409, "key_changed")
    assert answer(fix(w, {1: ["alpha"], 3: [" gamma "]})) == error(409, "key_unchanged")
    assert everything(w) == before


def test_a_question_of_another_test_is_unknown(h: Harness) -> None:
    w = World(h)
    SameTeacher(w, key=KEY | {4: ["delta"]})
    assert answer(fix(w, {4: ["x"]})) == error(400, "invalid_input")


def test_the_same_answers_in_another_order_are_a_change(h: Harness) -> None:  # #161
    w = World(h, key=KEY | {1: ["alpha", "omega"]})
    assert answer(fix(w, {1: ["alpha", "omega"]})) == error(409, "key_unchanged")
    res = fix(w, {1: ["omega", "alpha"]})
    assert answer(res) == (200, {"version": 2, "regraded": 0, "scoreChanged": 0})
    assert list(res.json) == ["version", "regraded", "scoreChanged"]
    assert items(h, w.test_id, 2)[1]["answers"] == ["omega", "alpha"]
    assert answer(fix(w, {1: ["omega", "alpha"]}, 2)) == error(409, "key_unchanged")
    assert answer(fix(w, {1: ["Omega", "alpha"]}, 2))[0] == 200  # and so is another case


# ---- the new version ----


def test_the_new_version_is_a_copy_with_the_corrected_answers(h: Harness) -> None:
    """Also #142: a corrected answer has origin `manual`."""
    w = World(h)
    tid = new_test(h, w.teacher, [1, 2, 3, 4])
    first = add_key(
        h,
        tid,
        {
            1: (["moss"], "scan", True, True),
            2: (["fern", "ash"], "text_layer", True, False),
            3: (["oak"], "import", True, True),
            4: (["elm"], "manual", True, False),
        },
    )
    h.owner_rows(
        "update keys.answer_key_versions set approved_at = '2026-01-02', approved_by = teacher_id"
        " where id = %s",
        (first,),
    )
    set_status(h, tid, "published")
    old = items(h, tid)
    # Question 4 is sent as it is, so it does not change.
    assert correct(h, w.teacher, tid, {4: ["elm"], 1: [" Pine ", "PINE", "yew"], 2: ["fern"]}).status == 200
    [one, two] = h.owner_rows(
        "select * from keys.answer_key_versions where test_id = %s order by version", (tid,)
    )
    assert (one["id"], one["approved_at"]) == (first, datetime(2026, 1, 2, tzinfo=one["approved_at"].tzinfo))
    assert two == {
        "id": two["id"],
        "test_id": UUID(tid),
        "teacher_id": w.teacher_id,
        "version": 2,
        "approved_at": h.now,
        "approved_by": w.teacher_id,
    }
    corrected = {
        "version_id": two["id"],
        "origin": "manual",
        "flagged": False,
        "source_page": None,
        "source_bbox": None,
        "reviewed_at": h.now,
        "reviewed_by": w.teacher_id,
    }
    assert items(h, tid, 2) == {
        1: old[1] | corrected | {"answers": ["Pine", "yew"]},
        2: old[2] | corrected | {"answers": ["fern"]},
        3: old[3] | {"version_id": two["id"]},
        4: old[4] | {"version_id": two["id"]},
    }
    assert items(h, tid) == old
    # The next one starts from version 2, not from every version.
    assert correct(h, w.teacher, tid, {3: ["fir"]}, 2).status == 200
    assert {n: i["answers"] for n, i in items(h, tid, 3).items()} == {
        1: ["Pine", "yew"],
        2: ["fern"],
        3: ["fir"],
        4: ["elm"],
    }
    log = h.owner_rows(
        """select actor_id, entity, before, after from audit_log
           where action = 'key.correct' and entity_id = %s order by created_at, id""",
        (tid,),
    )
    assert log[0] == {
        "actor_id": w.teacher_id,
        "entity": "test",
        "before": None,
        "after": {
            "questions": [1, 2],
            "count": 2,
            "fromVersion": 1,
            "toVersion": 2,
            "regraded": 0,
            "scoreChanged": 0,
        },
    }


def test_the_audit_lists_the_corrected_questions_in_order(h: Harness) -> None:  # #164
    w = World(h)
    assert fix(w, {3: ["x"], 1: ["y"]}).status == 200
    [log] = h.owner_rows(
        "select after from audit_log where action = 'key.correct' and entity_id = %s", (w.test_id,)
    )
    assert log["after"]["questions"] == [1, 3]


# ---- grading again ----


def marks(h: Harness, attempt: str, run: int) -> list[tuple[Any, ...]]:
    """In the order they were stored."""
    rows = h.owner_rows(
        """select i.question_number, i.given, i.correct, i.reason, i.accepted
           from keys.grading_items i join keys.grading_runs r on r.id = i.run_id
           where r.attempt_id = %s and r.run = %s order by i.ctid""",
        (attempt, run),
    )
    return [tuple(r.values()) for r in rows]


def test_exactly_the_finished_attempts_of_the_test_are_graded_again(h: Harness) -> None:
    w = World(h, count=3)
    other = SameTeacher(w, key={1: ["one"], 2: ["two"], 3: ["three"], 4: ["four"]})
    other.do(other.assign(), {1: "one"})
    # Version 1 has no row for question 3, so nothing is right there.
    h.owner_rows("alter table keys.answer_key_items disable trigger user")
    h.owner_rows(
        """delete from keys.answer_key_items where question_number = 3 and version_id =
             (select id from keys.answer_key_versions where test_id = %s)""",
        (w.test_id,),
    )
    h.owner_rows("alter table keys.answer_key_items enable trigger user")
    aid = w.assign()
    done = [w.do(aid, {1: "one", 3: "gamma"}), w.do(aid, {1: "alpha", 2: " "}, who=1)]
    still_open = w.do(aid, {1: "one"}, who=2, submit=False)
    before, noise = everything(w), everything(other)

    assert answer(fix(w, {1: ["one"]})) == (200, {"version": 2, "regraded": 2, "scoreChanged": 2})

    missing = (3, "gamma", False, "wrong", [])
    assert marks(h, done[0], 2) == [
        (1, "one", True, "correct", ["one"]),
        (2, None, False, "blank", ["beta"]),
        missing,
    ]
    assert marks(h, done[1], 2) == [
        (1, "alpha", False, "wrong", ["one"]),
        (2, None, False, "blank", ["beta"]),
        (3, None, False, "blank", []),
    ]
    [run] = [r for r in w.runs(done[0]) if r["run"] == 2]
    assert {k: run[k] for k in ("version", "rules_version", "test_type", "correct", "total", "band")} == {
        "version": 2,
        "rules_version": "standard-1",
        "test_type": "course",
        "correct": 1,
        "total": 3,
        "band": None,
    }
    assert float(run["percent"]) == 33.33
    assert w.runs(still_open) == []
    stored = h.owner_rows(
        "select attempt_id::text as id from keys.grading_runs where key_version_id = %s order by ctid",
        (run["key_version_id"],),
    )
    assert [r["id"] for r in stored] == sorted(done)
    after = everything(w)
    for old, new in zip(before[:5], after[:5], strict=True):
        assert [row for row in new if row in old] == old and len(new) > len(old)
    assert after[6:] == before[6:]
    assert everything(other) == noise


def test_comments_and_causes_stay_as_they_are(h: Harness) -> None:
    w = World(h)
    attempt = w.do(w.assign(mode="practice"), {1: "one", 2: "two"})
    for what, body in (("comments/1", {"text": "Look again"}), ("causes/2", {"cause": "trap"})):
        assert request(h, w.teacher, "PUT", f"/api/attempts/{attempt}/{what}", body).status in (200, 201, 204)
    before = everything(w)
    assert [len(rows) for rows in before[-2:]] == [1, 1]
    assert fix(w, {1: ["one"], 2: ["two"]}).json["scoreChanged"] == 1
    assert everything(w)[6:] == before[6:]


@pytest.mark.parametrize(
    ("state", "assigned", "jobs"),
    [
        (None, "this", ["queued"]),
        (None, "another", []),
        ("queued", "this", ["queued"]),
        ("running", "this", ["running"]),
        ("done", "this", ["done", "queued"]),
        ("failed", "this", ["failed", "queued"]),
    ],
)
def test_explanations_are_asked_for_once_and_only_for_an_assigned_test(
    h: Harness, state: str | None, assigned: str, jobs: list[str]
) -> None:
    w = World(h)
    (w if assigned == "this" else SameTeacher(w)).assign()
    h.owner_rows("delete from explain_jobs where test_id = %s", (w.test_id,))
    if state:
        h.owner_rows(
            "insert into explain_jobs (test_id, teacher_id, state) values (%s, %s, %s)",
            (w.test_id, w.teacher_id, state),
        )
    assert fix(w, {1: ["one"]}).status == 200
    rows = h.owner_rows(
        "select state, teacher_id from explain_jobs where test_id = %s order by state", (w.test_id,)
    )
    assert [r["state"] for r in rows] == jobs
    assert {r["teacher_id"] for r in rows} <= {w.teacher_id}


# ---- history ----


def test_history_of_a_seeded_test(h: Harness) -> None:
    w = World(h, count=3)
    # Sorted by name, then by id: two students are called Zoe, and Ann has the last id.
    w.students.sort(key=lambda s: s.id)
    for student, name in zip(w.students, ("Zoe", "Zoe", "Ann"), strict=True):
        h.owner_rows("update users set display_name = %s where id = %s", (name, student.id))
    # The assignment that opens later has the lower id.
    second, first = sorted(w.assign(maxAttempts=2) for _ in range(2))
    h.owner_rows("update assignments set opens_at = '2026-11-22T04:30:00Z' where id = %s", (second,))
    other = SameTeacher(w, key=KEY | {4: ["delta"]})
    other.do(other.assign(), {1: "one"})
    # The later try has the lower id, which is the order they are graded in.
    late, early = sorted(w.do(second, {1: "one"}) for _ in range(2))
    for attempt, number in ((early, 9), (late, 2), (early, 1)):
        h.owner_rows("update attempts set number = %s where id = %s", (number, attempt))
    both = w.do(first, {1: "one", 2: "two"})
    zoes = w.do(first, {1: "one"}, who=1)
    anns = w.do(first, {1: "one"}, who=2)
    w.do(second, {1: "one"}, who=1, submit=False)
    for base in (1, 2, 3):
        assert fix(other, {1: [f"other{base}"], 4: [f"more{base}"]}, base).status == 200

    assert fix(w, {1: ["one"]}).status == 200
    h.now, start = datetime(2026, 11, 22, 9, tzinfo=UTC), h.now
    try:
        assert fix(w, {3: ["x"], 2: ["two"]}, 2).status == 200
    finally:
        h.now = start
    # Graded once more with the same key: not a correction, whatever the score.
    h.owner_rows(
        """insert into keys.grading_runs (attempt_id, teacher_id, run, key_version_id, rules_version,
             test_type, correct, total, percent)
           select attempt_id, teacher_id, 4, key_version_id, rules_version, test_type, 0, total, 0
           from keys.grading_runs where attempt_id = %s and run = 3""",
        (anns,),
    )

    res = request(h, w.teacher, "GET", f"/api/tests/{w.test_id}/key/history")
    assert res.status == 200
    assert list(res.json) == ["version", "submittedAttempts", "corrections"]
    assert (res.json["version"], res.json["submittedAttempts"]) == (3, 5)

    def line(attempt: str, name: str, aid: str, number: int, before: int, after: int) -> Json:
        return {
            "attemptId": attempt,
            "studentName": name,
            "assignmentId": aid,
            "assignmentTitle": "M3 test · M3 class",
            "assignmentOpensAt": OPEN if aid == first else "2026-11-22T04:30:00Z",
            "attemptNumber": number,
            "before": {"correct": before, "total": 3},
            "after": {"correct": after, "total": 3},
        }

    newest, oldest = res.json["corrections"]
    assert newest == {
        "version": 3,
        "approvedAt": "2026-11-22T09:00:00Z",
        "questions": [2, 3],
        "regraded": 5,
        "scoreChanged": 1,
        "attempts": [line(both, "Zoe", first, 1, 1, 2)],
    }
    assert oldest == {
        "version": 2,
        "approvedAt": start.isoformat().replace("+00:00", "Z"),
        "questions": [1],
        "regraded": 5,
        "scoreChanged": 5,
        "attempts": [
            line(anns, "Ann", first, 1, 0, 1),
            line(both, "Zoe", first, 1, 0, 1),
            line(early, "Zoe", second, 1, 0, 1),
            line(late, "Zoe", second, 2, 0, 1),
            line(zoes, "Zoe", first, 1, 0, 1),
        ],
    }
    assert list(oldest) == ["version", "approvedAt", "questions", "regraded", "scoreChanged", "attempts"]
    assert list(oldest["attempts"][0]) == list(line("", "", "", 1, 0, 0))
    assert list(oldest["attempts"][0]["before"]) == ["correct", "total"]


def test_history_of_a_draft_leaves_out_versions_that_are_not_approved(h: Harness) -> None:
    w = World(h)
    tid = new_test(h, w.teacher, [1, 2])
    for version, word in ((1, "moss"), (2, "fern")):
        add_key(h, tid, {1: ([word], "manual", False, False)}, version)
    res = request(h, w.teacher, "GET", f"/api/tests/{tid}/key/history")
    assert answer(res) == (200, {"version": None, "submittedAttempts": 0, "corrections": []})


def test_history_of_another_teacher_is_not_found(h: Harness) -> None:
    w, stranger = World(h), World(h)
    for cookie, tid in ((stranger.teacher, w.test_id), (w.teacher, str(uuid4()))):
        res = request(h, cookie, "GET", f"/api/tests/{tid}/key/history")
        assert answer(res) == error(404, "not_found")


# ---- one transaction ----


@contextmanager
def raising(h: Harness, table: str, event: str, message: str, when: str = "true") -> Iterator[None]:
    h.owner_rows(
        f"""create function public.test_raise() returns trigger language plpgsql security definer as $$
            begin if {when} then raise exception '{message}'; end if; return null; end $$"""
    )
    h.owner_rows(
        f"create trigger test_raise after {event} on {table}"
        " for each row execute function public.test_raise()"
    )
    try:
        yield
    finally:
        h.owner_rows("drop function public.test_raise() cascade")


SECOND = """exists (select 1 from keys.grading_runs r
            where r.key_version_id = new.key_version_id and r.attempt_id <> new.attempt_id)"""


@pytest.mark.parametrize(
    ("table", "event", "when"),
    [
        ("keys.answer_key_versions", "insert", "true"),
        ("keys.answer_key_items", "update", "true"),
        ("keys.answer_key_versions", "update", "true"),
        ("keys.grading_runs", "insert", SECOND),
        ("explain_jobs", "insert", "true"),
        ("audit_log", "insert", "new.action = 'key.correct'"),
    ],
    ids=["version", "answers", "approval", "second attempt", "explanations", "audit"],
)
def test_when_one_step_fails_nothing_is_written(h: Harness, table: str, event: str, when: str) -> None:
    w = World(h, count=2)
    aid = w.assign()
    for who in (0, 1):
        w.do(aid, {1: "one"}, who=who)
    h.owner_rows("delete from explain_jobs where test_id = %s", (w.test_id,))
    before = everything(w)
    with raising(h, table, event, "not_found", when):  # and it is never read as "no such test"
        assert answer(fix(w, {1: ["one"]})) == error(500, "internal_error")
    assert everything(w) == before
    assert answer(fix(w, {1: ["one"]})) == (200, {"version": 2, "regraded": 2, "scoreChanged": 2})


@pytest.mark.parametrize("name", ["not_found", "attempt_open", "stale_key", "test_locked"])
def test_a_fault_while_storing_a_grade_is_an_internal_error(h: Harness, name: str) -> None:
    w = World(h)
    w.do(w.assign(), {1: "one"})
    with raising(h, "keys.grading_runs", "insert", name):
        assert answer(fix(w, {1: ["one"]})) == error(500, "internal_error")


def test_the_order_of_the_writes(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    grading = ("keys.grading_runs", "keys.grading_items", "explain_jobs")
    monkeypatch.setattr(authoring, "TABLES", (*authoring.TABLES, *grading))
    w = World(h)
    w.do(w.assign(), {1: "one"})
    h.owner_rows("delete from explain_jobs where test_id = %s", (w.test_id,))
    with steps(h) as done:
        assert fix(w, {1: ["one"], 2: ["two"]}).status == 200
    assert done == [
        "insert answer_key_versions",
        "insert answer_key_items",
        "update answer_key_items",
        "update answer_key_versions",  # the approval: a trigger freezes the version from here on
        "insert grading_runs",
        "insert grading_items",
        "insert explain_jobs",
        "insert audit_log",
    ]


# ---- connections, locks and waiting ----

TRACE = re.compile(
    r"role (npa_\w+)|(for (?:update|share)$)|(insert into [\w.]+|^update [\w.]+)"
    r"|app\.(attempt_\w+|explain_\w+)"
)


class Watch:
    """Connections in the order they were taken, with what each ran. `before` runs work ahead of a step."""

    def __init__(self) -> None:
        self.connections: list[list[str]] = []
        self.before: dict[str, Callable[[], object]] = {}


@pytest.fixture
def watch(h: Harness, monkeypatch: pytest.MonkeyPatch) -> Watch:
    record = Watch()
    real = h.db.app_pool.connection

    @contextmanager
    def recording(*args: Any, **kwargs: Any) -> Iterator[Any]:
        with real(*args, **kwargs) as conn:
            ran: list[str] = []
            record.connections.append(ran)
            execute = conn.execute

            def spy(query: Any, *rest: Any, **named: Any) -> Any:
                if match := TRACE.search(str(query).strip()):
                    step = next(filter(None, match.groups()))
                    ran.append(step)
                    if work := record.before.pop(step, None):
                        work()
                return execute(query, *rest, **named)

            conn.execute = spy  # type: ignore[method-assign]
            try:
                yield conn
            finally:
                del conn.execute

    monkeypatch.setattr(h.db.app_pool, "connection", recording)
    return record


# By then the correction holds the test row and has approved the new version.
GRADING = "attempt_result_row"


def test_connections_roles_and_steps_of_a_correction(h: Harness, watch: Watch) -> None:
    w = World(h, count=2)
    aid = w.assign()
    for who in (0, 1):
        w.do(aid, {1: "one"}, who=who)
    watch.connections.clear()
    assert fix(w, {1: ["one"]}).status == 200
    session, plain, tx = watch.connections
    assert session == []
    # Taken first and without a role: teachers may not read release facts, and nothing else is read here.
    assert plain == ["attempt_result_row"]
    assert tx == [
        "npa_teacher",
        "for update",
        "insert into keys.answer_key_versions",
        "insert into keys.answer_key_items",  # the copy
        "insert into keys.answer_key_items",  # the corrected answer
        "update keys.answer_key_items",
        "update keys.answer_key_versions",
        "attempt_store_regrade",
        "attempt_store_regrade",
        "insert into explain_jobs",
        "insert into audit_log",
    ]


def test_a_correction_needs_no_connection_after_the_lock(h: Harness, watch: Watch) -> None:
    w = World(h)
    w.do(w.assign(), {1: "one"})
    pool = h.db.app_pool
    taken: list[Any] = []

    def take_the_rest() -> None:
        taken.extend(pool.getconn(timeout=5) for _ in range(pool.max_size - 2))
        with pytest.raises(Exception, match="couldn't get a connection"):
            pool.getconn(timeout=0.1)

    watch.before["for update"] = take_the_rest
    started = monotonic()
    try:
        assert fix(w, {1: ["one"]}).status == 200
        assert monotonic() - started < 10
        assert len(taken) == pool.max_size - 2
    finally:
        for conn in taken:
            pool.putconn(conn)


def wait_for_locks(h: Harness, count: int = 1) -> None:
    until = monotonic() + 10
    while (
        h.owner_rows(
            """select count(*) as n from pg_stat_activity
               where datname = current_database() and wait_event_type = 'Lock'"""
        )[0]["n"]
        < count
    ):
        assert monotonic() < until, "nobody waited for the lock"
        sleep(0.01)


@contextmanager
def held(h: Harness, lock: str, *params: Any) -> Iterator[None]:
    """Holds a lock, at most 12 seconds: cut off then, and the block fails."""
    with psycopg.connect(h.db.url) as other:
        other.execute("set idle_in_transaction_session_timeout = '12s'")
        other.execute(lock.encode(), params or None)
        yield
        other.execute("select 1")


def test_the_time_is_read_after_the_wait_for_the_lock(h: Harness) -> None:
    w = World(h, count=2)  # the second student never starts, so the due time releases the result
    attempt = w.do(w.assign(), {1: "one"})
    due, start = datetime(2026, 11, 23, 4, tzinfo=UTC), h.now
    after = due.replace(minute=1)
    try:
        h.now = due.replace(hour=3)
        with held(h, "select 1 from tests where id = %s for update", w.test_id):
            job = Background(lambda: fix(w, {1: ["one"]}))
            wait_for_locks(h)
            h.now = after
        assert job.finish().status == 200
    finally:
        h.now = start
    [_, run] = w.runs(attempt)
    assert run["score_changed_after_release"] is True
    [version] = h.owner_rows(
        "select approved_at from keys.answer_key_versions where id = %s", (run["key_version_id"],)
    )
    assert version["approved_at"] == after
    assert items(h, w.test_id, 2)[1]["reviewed_at"] == after


def test_the_test_is_locked_before_the_explanation_jobs(h: Harness) -> None:
    w = World(h)
    w.assign()
    test_row = "select 1 from tests where id = %s for update nowait"
    with held(h, "lock table explain_jobs in share mode"):
        job = Background(lambda: fix(w, {1: ["one"]}))
        wait_for_locks(h)
        with pytest.raises(psycopg.errors.LockNotAvailable):
            h.owner_rows(test_row, (w.test_id,))
    assert job.finish().status == 200
    with held(h, "select 1 from tests where id = %s for update", w.test_id):
        job = Background(lambda: fix(w, {1: ["two"]}, 2))
        wait_for_locks(h)
        with psycopg.connect(h.db.url) as probe:
            probe.execute("lock table explain_jobs in access exclusive mode nowait")
            probe.rollback()
    assert job.finish().status == 200


def begin(w: World, who: int = 0) -> tuple[str, str]:
    """An open attempt with a wrong answer that the correction makes right, and its writer token."""
    aid = w.assign()
    with w.h.later(hours=2):
        attempt, token = enter(w.h, w.students[who], aid)
        assert save(w.h, w.students[who], attempt, token, item(1, "one", 1)).status == 200
    return attempt, token


Finish = Callable[[World, str, str], Any]
FINISH: dict[str, tuple[float, Finish]] = {
    "submit": (
        2,
        lambda w, attempt, token: request(
            w.h, w.students[0].cookie, "POST", f"/api/attempts/{attempt}/submit", {"writerToken": token}
        ).status,
    ),
    "sweep": (5, lambda w, *_: 200 if sweep_once(w.h.app.state.ctx) == 1 else 0),
}


@pytest.fixture
def nothing_open(h: Harness) -> None:
    """Settles what other tests left open, so the sweep below has one attempt."""
    with h.later(days=30):
        sweep_once(h.app.state.ctx, limit=1000)


@pytest.mark.parametrize("how", FINISH)
def test_an_attempt_finished_during_a_correction_gets_the_new_key(
    h: Harness, watch: Watch, nothing_open: None, how: str
) -> None:
    w = World(h)
    hours, finish = FINISH[how]
    attempt, token = begin(w)
    jobs: list[Background] = []

    def start() -> None:
        jobs.append(Background(lambda: finish(w, attempt, token)))
        wait_for_locks(h)

    with h.later(hours=hours):
        watch.before[GRADING] = start
        assert fix(w, {1: ["one"]}).json == {"version": 2, "regraded": 0, "scoreChanged": 0}
        assert jobs[0].finish() == 200
    assert [(r["run"], r["version"], r["correct"]) for r in w.runs(attempt)] == [(1, 2, 1)]


@pytest.mark.parametrize("how", FINISH)
def test_a_correction_during_a_finish_grades_that_attempt_again(
    h: Harness, nothing_open: None, how: str
) -> None:
    w = World(h)
    hours, finish = FINISH[how]
    attempt, token = begin(w)
    with h.later(hours=hours):
        with held(h, "lock table keys.grading_runs in share mode"):
            first = Background(lambda: finish(w, attempt, token))
            wait_for_locks(h)
            second = Background(lambda: fix(w, {1: ["one"]}))
            wait_for_locks(h, 2)
        assert first.finish() == 200
        assert second.finish().json == {"version": 2, "regraded": 1, "scoreChanged": 1}
    assert [(r["run"], r["version"], r["correct"]) for r in w.runs(attempt)] == [(1, 1, 0), (2, 2, 1)]


def test_an_open_attempt_is_not_locked_and_an_answer_sent_meanwhile_counts(h: Harness, watch: Watch) -> None:
    w = World(h)
    attempt, token = begin(w)
    jobs: list[Background] = []

    def save_more() -> None:
        with psycopg.connect(h.db.url) as probe:
            probe.execute("select 1 from attempts where id = %s for update nowait", (attempt,))
        body = {"writerToken": token, "items": [item(2, "beta", 2)]}
        url = f"/api/attempts/{attempt}/answers"
        jobs.append(Background(lambda: request(h, w.students[0].cookie, "PUT", url, body).status))
        wait_for_locks(h)  # checking whether the time is up reads the key, so it waits for the correction

    with h.later(hours=2):
        watch.before["insert into audit_log"] = save_more
        assert fix(w, {1: ["one"]}).status == 200
        assert jobs[0].finish() == 200
        assert submit_with(h, w.students[0], attempt, token).status == 200
    assert [(r["version"], r["correct"]) for r in w.runs(attempt)] == [(2, 2)]


def test_a_second_correction_waits_and_is_refused(h: Harness, watch: Watch) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "one", 2: "two"})
    jobs: list[Background] = []

    def again() -> None:
        jobs.append(Background(lambda: fix(w, {2: ["two"]})))
        wait_for_locks(h)

    watch.before[GRADING] = again
    assert fix(w, {1: ["one"]}).status == 200
    assert answer(jobs[0].finish()) == error(409, "key_changed")
    assert [r["version"] for r in w.runs(attempt)] == [1, 2]


@pytest.mark.parametrize("first", ["correction", "review"])
def test_a_review_page_and_a_correction_never_wait_for_each_other(
    h: Harness, watch: Watch, first: str
) -> None:
    teacher, tid, student, attempt = explained(h, f"kcc-{first}")
    pages: list[Background] = []

    def open_page() -> None:
        url = f"/api/attempts/{attempt}/review"
        pages.append(Background(lambda: request(h, student.cookie, "GET", url)))
        wait_for_locks(h)

    with h.later(hours=3):
        if first == "correction":
            watch.before[GRADING] = open_page
            fixed = correct(h, teacher, tid, {1: ["C"]})
        else:
            with held(h, "lock table explain_jobs in share mode"):
                open_page()
                job = Background(lambda: correct(h, teacher, tid, {1: ["C"]}))
                wait_for_locks(h, 2)
            fixed = job.finish()
        page = pages[0].finish()
    assert (fixed.status, page.status, page.json["released"]) == (200, 200, True)
    found = h.owner_rows("select state from explain_jobs where test_id = %s", (tid,))
    assert [j["state"] for j in found] == ["queued"]


def test_history_waits_for_a_correction_and_shows_it_whole(h: Harness, watch: Watch) -> None:
    w = World(h)
    w.do(w.assign(), {1: "one"})
    url = f"/api/tests/{w.test_id}/key/history"
    jobs: list[Background] = []

    def read() -> None:
        jobs.append(Background(lambda: request(h, w.teacher, "GET", url)))
        wait_for_locks(h)

    watch.before[GRADING] = read
    assert fix(w, {1: ["one"]}).status == 200
    shown = jobs[0].finish().json
    assert shown["version"] == 2
    assert [(c["version"], c["regraded"], c["scoreChanged"]) for c in shown["corrections"]] == [(2, 1, 1)]
    # Readers do not wait for each other.
    with held(h, "select 1 from tests where id = %s for share", w.test_id):
        assert request(h, w.teacher, "GET", url).json == shown
