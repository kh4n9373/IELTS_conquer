"""What the attempt API promises: exact JSON, which error wins, transactions, locks and failed grading."""

import json
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from typing import Any
from uuid import uuid4

import pytest
from fakes import MemoryFileStore
from fastapi.testclient import TestClient
from m3_helpers import StudentRef, sweep_once
from test_assignment_contract import answer, broken, error, while_locked
from test_attempts import SECRETS, Room, answers, enter, item, save, start, submit_with
from test_key_corrections import World

from conftest import Harness, Result
from npa_api.app import build_app
from npa_api.grading.domain import run as grading_run
from npa_api.server import create_app
from npa_api.testing import url_for

# The harness clock says 03:00. An attempt entered at 05:00 ends at 06:00, and at 06:00:30 with grace.
ENTER = {"hours": 2}
LAST_MOMENT = {"hours": 3, "seconds": 30}
OVER = {"hours": 3, "seconds": 30, "microseconds": 1}
ENTERED, DEADLINE = "2026-11-22T05:00:00", "2026-11-22T06:00:00"


@pytest.fixture(scope="module")
def room(h: Harness) -> Room:
    return Room(h)


@pytest.fixture
def opened(h: Harness, room: Room) -> tuple[StudentRef, str, str]:
    """A student in the exam room, with question 1 answered."""
    student = room.students[0]
    with h.later(**ENTER):
        attempt, token = enter(h, student, room.assign(h))
        assert save(h, student, attempt, token, item(1, "mine", 1)).status == 200
    return student, attempt, token


def claim(h: Harness, student: StudentRef, attempt: str) -> Result:
    return h.call(student.cookie, "POST", f"/api/attempts/{attempt}/claim")


def look(h: Harness, student: StudentRef, attempt: str, what: str = "") -> Result:
    return h.call(student.cookie, "GET", f"/api/attempts/{attempt}{what}")


def stored(h: Harness, attempt: str) -> dict[str, Any]:
    [row] = h.owner_rows(
        """select status, finalized_at, writer_token,
                  (select count(*) from keys.grading_runs r where r.attempt_id = a.id) as runs,
                  (select coalesce(jsonb_agg(jsonb_build_array(x.question_number, x.value)
                                             order by x.question_number), '[]')
                   from attempt_answers x where x.attempt_id = a.id) as answers,
                  (select count(*) from late_answers l where l.attempt_id = a.id) as late
           from attempts a where id = %s""",
        (attempt,),
    )
    return row


def failing_grade(*_: Any) -> Any:
    raise ValueError("typed-by-a-student")


# JSON


def test_student_json(h: Harness, room: Room) -> None:
    student, aid = room.students[0], room.assign(h)
    audited = h.owner_rows("select count(*) as n from audit_log")
    seen = []
    with h.later(**ENTER):
        started = start(h, student, aid)
        [row] = h.owner_rows("select id, device_type from attempts where assignment_id = %s", (aid,))
        attempt = str(row["id"])
        assert answer(started) == (200, {"attemptId": attempt}) and row["device_type"] == "desktop"
        claimed = claim(h, student, attempt)
        token = stored(h, attempt)["writer_token"]
        assert answer(claimed) == (200, {"writerToken": token}) and re.fullmatch("[0-9a-f]{64}", token)
        assert claimed.headers["cache-control"] == "no-store"
        saved = save(h, student, attempt, token, item(2, "two", 7, True), item(1, "one", 8))
        assert saved.status == 200
        assert list(saved.json) == ["accepted", "late", "serverNow"]
        assert saved.json == {
            "accepted": [{"number": 2, "seq": 7}, {"number": 1, "seq": 8}],
            "late": [],
            "serverNow": f"{ENTERED}Z",
        }
        view = look(h, student, attempt)
        questions = [
            {"number": n, "type": "short_answer", "wordLimit": 3, "group": None, "prompt": "", "options": []}
            for n in (1, 2)
        ]
        section = {"position": 1, "title": "Passage 1", "body": "", "passagePages": [1, 2]}
        assert answer(view) == (
            200,
            {
                "title": "M3 test",
                "authoring": "pdf",
                "durationMinutes": 60,
                "pageCount": 4,
                "questionCount": 2,
                "mode": "exam",
                "status": "in_progress",
                "deadlineAt": f"{DEADLINE}+00:00",
                "serverNow": f"{ENTERED}+00:00",
                "sections": [section | {"questionPages": [3], "numbers": [1, 2]}],
                "questions": questions,
                "answers": [
                    {"number": 1, "value": "one", "marked": False, "seq": 8},
                    {"number": 2, "value": "two", "marked": True, "seq": 7},
                ],
            },
        )
        pdf = look(h, student, attempt, "/pdf-url")
        assert (pdf.status, list(pdf.json), pdf.json["expiresIn"]) == (200, ["url", "expiresIn"], 300)
        assert pdf.json["url"].startswith("https://files.test/") and pdf.json["url"].endswith("?expires=300")
        assert pdf.headers["cache-control"] == "no-store"
        done = submit_with(h, student, attempt, token)
        assert answer(done) == (200, {"status": "submitted", "finalizedAt": f"{ENTERED}Z"})
        assert list(done.json) == ["status", "finalizedAt"]
        seen += [started, claimed, saved, view, pdf, done, look(h, student, attempt)]
    text = json.dumps([r.json for r in seen])
    assert not any(accepted in text for [accepted] in SECRETS.values())
    assert h.owner_rows("select count(*) as n from audit_log") == audited  # attempts are not audited


# Which error wins


def test_the_first_failing_check_decides_the_error(
    h: Harness, room: Room, opened: tuple[StudentRef, str, str]
) -> None:
    student, attempt, token = opened
    stranger, outside = room.outsiders[0], item(99, "x", 1)
    with h.later(**ENTER):
        # The shape of a request is checked before whose attempt it is.
        assert answer(save(h, stranger, attempt, "", outside)) == error(400, "invalid_input")
        assert answer(submit_with(h, stranger, attempt, "")) == error(400, "invalid_input")
        for who, which in ((stranger, attempt), (student, str(uuid4()))):
            assert answer(claim(h, who, which)) == error(404, "not_found")
            assert answer(look(h, who, which)) == error(404, "not_found")
            assert answer(look(h, who, which, "/pdf-url")) == error(404, "not_found")
            assert answer(save(h, who, which, "stale", outside)) == error(404, "not_found")
            assert answer(submit_with(h, who, which, "stale")) == error(404, "not_found")
        h.owner_rows("update class_members set removed_at = now() where student_id = %s", (student.id,))
        try:
            assert answer(save(h, student, attempt, "stale", outside)) == error(403, "removed_from_class")
            assert answer(submit_with(h, student, attempt, "stale")) == error(403, "removed_from_class")
        finally:
            h.owner_rows("update class_members set removed_at = null where student_id = %s", (student.id,))
        assert answer(save(h, student, attempt, "stale", outside)) == error(409, "stale_device")
        assert answer(save(h, student, attempt, token, outside)) == error(400, "invalid_input")
    assert stored(h, attempt)["status"] == "in_progress"
    assert stored(h, attempt)["answers"] == [[1, "mine"]]


def test_one_bad_answer_saves_none_of_them(h: Harness, opened: tuple[StudentRef, str, str]) -> None:
    student, attempt, token = opened
    with h.later(**ENTER):
        res = save(h, student, attempt, token, item(1, "newer", 2), item(99, "x", 1))
        assert answer(res) == error(400, "invalid_input")
    assert stored(h, attempt)["answers"] == [[1, "mine"]]


def test_a_finished_attempt_stays_finished(h: Harness, opened: tuple[StudentRef, str, str]) -> None:
    student, attempt, token = opened
    with h.later(**ENTER):
        first = submit_with(h, student, attempt, token)
    with h.later(hours=2, minutes=5):
        assert answer(claim(h, student, attempt)) == error(409, "attempt_closed")
        assert answer(look(h, student, attempt, "/pdf-url")) == error(409, "attempt_closed")
        assert answer(save(h, student, attempt, "stale", item(1, "x", 9))) == error(409, "stale_device")
        late = save(h, student, attempt, token, item(1, "x", 9))
        assert (late.status, late.json["accepted"], late.json["late"]) == (200, [], [1])
        assert answer(submit_with(h, student, attempt, "stale")) == error(409, "stale_device")
        assert answer(submit_with(h, student, attempt, token)) == answer(first)
        assert look(h, student, attempt).json["status"] == "submitted"
    now = stored(h, attempt)
    assert (now["runs"], now["answers"], now["late"]) == (1, [[1, "mine"]], 1)


def test_an_attempt_nobody_claimed_cannot_be_written(h: Harness, room: Room) -> None:
    student = room.students[0]
    with h.later(**ENTER):
        attempt = str(start(h, student, room.assign(h)).json["attemptId"])
        assert answer(submit_with(h, student, attempt, "None")) == error(409, "stale_device")
        assert answer(save(h, student, attempt, "None", item(1, "x", 1))) == error(409, "stale_device")


def test_each_attempt_has_its_own_token_and_state(h: Harness, room: Room) -> None:
    student, aid = room.students[0], room.assign(h)
    with h.later(**ENTER):
        one, first = enter(h, student, aid)
        assert submit_with(h, student, one, first).status == 200
    with h.later(hours=2, minutes=10):
        two, second = enter(h, student, aid)
        assert two != one
        assert answer(submit_with(h, student, two, first)) == error(409, "stale_device")
        assert answer(submit_with(h, student, one, second)) == error(409, "stale_device")
        at = {one: f"{ENTERED}Z", two: "2026-11-22T05:10:00Z"}
        for attempt, token in ((two, second), (one, first)):
            done = submit_with(h, student, attempt, token)
            assert answer(done) == (200, {"status": "submitted", "finalizedAt": at[attempt]})


class BrokenStore(MemoryFileStore):
    def signed_url(self, key: str, seconds: int) -> str:
        raise RuntimeError(key)


@pytest.mark.parametrize("store", [None, BrokenStore()])
def test_pdf_without_storage_is_503_after_the_ownership_check(
    h: Harness, room: Room, opened: tuple[StudentRef, str, str], store: Any
) -> None:
    student, attempt, _ = opened
    app = build_app(
        pool=h.db.app_pool,
        mailer=h,
        public_url="http://app.test",
        secure_cookies=False,
        now=lambda: h.now,
        rate_limit=False,
        store=store,
    )
    client = TestClient(app)

    def pdf(who: StudentRef) -> tuple[int, Any]:
        res = client.get(f"/api/attempts/{attempt}/pdf-url", headers={"cookie": who.cookie})
        return res.status_code, res.json()

    with h.later(**ENTER):
        assert pdf(student) == error(503, "storage_unavailable")
        assert pdf(room.outsiders[0]) == error(404, "not_found")


# Transactions


@pytest.fixture
def transactions(h: Harness, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """One entry per transaction: its database role, what it called, and whether it was undone."""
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
                    steps.extend(re.findall(r"(?:role |app\.|from )(npa_\w+|\w+(?=\()|attempts)", str(query)))
                    return execute(query, *rest, **named)

                conn.execute = spy  # type: ignore[method-assign]
                try:
                    yield conn
                finally:
                    del conn.execute
        except Exception:
            steps.append("undone")
            raise

    monkeypatch.setattr(h.db.app_pool, "connection", recording)
    return seen


SESSION = ["session_identity"]
NOT_DUE = ["attempt_lock_for_grading"]
SETTLED = ["attempt_lock_for_grading", "attempt_store_grade"]


def test_number_and_order_of_transactions(h: Harness, room: Room, transactions: list[list[str]]) -> None:
    student, aid = room.students[0], room.assign(h)

    def ran() -> list[list[str]]:
        out = transactions.copy()
        transactions.clear()
        return out

    with h.later(**ENTER):
        ran()
        attempt = str(start(h, student, aid).json["attemptId"])
        assert ran() == [SESSION, ["npa_student", "attempt_start"]]
        token = claim(h, student, attempt).json["writerToken"]
        assert ran() == [SESSION, NOT_DUE, ["npa_student", "attempt_claim"]]
        look(h, student, attempt)
        assert ran() == [SESSION, NOT_DUE, ["npa_student", "attempt_room"]]
        look(h, student, attempt, "/pdf-url")
        assert ran() == [SESSION, ["npa_student", "attempt_pdf_key"]]
        save(h, student, attempt, token, item(1, "x", 1))
        assert ran() == [SESSION, NOT_DUE, ["npa_student", "attempt_save"]]
        save(h, student, attempt, token, item(99, "x", 1))
        assert ran() == [SESSION, NOT_DUE, ["npa_student", "attempt_save", "undone"]]
        gate = ["npa_student", "attempt_assert_active", "attempts"]
        submit_with(h, student, attempt, "stale")
        assert ran() == [SESSION, gate]
        submit_with(h, student, attempt, token)
        assert ran() == [SESSION, gate, NOT_DUE, SETTLED, ["npa_student", "attempts"]]
        late, token = enter(h, student, aid)
        ran()
    with h.later(**OVER):
        save(h, student, late, token, item(1, "x", 1))
        assert ran() == [SESSION, SETTLED, ["npa_student", "attempt_save"]]


def test_the_sweep_settles_the_oldest_first_each_on_its_own(
    h: Harness, room: Room, transactions: list[list[str]]
) -> None:
    h.owner_rows("update attempts set status = 'submitted' where status = 'in_progress'")
    first, second = room.students
    aid = room.assign(h)
    with h.later(hours=2, minutes=1):
        newer, _ = enter(h, second, aid)
    with h.later(**ENTER):
        older, _ = enter(h, first, aid)
    transactions.clear()
    with h.later(hours=3, minutes=5):
        assert sweep_once(h.app.state.ctx, limit=1) == 1
        assert [stored(h, a)["status"] for a in (older, newer)] == ["auto_submitted", "in_progress"]
        assert sweep_once(h.app.state.ctx) == 1
        assert sweep_once(h.app.state.ctx) == 0
    assert transactions == [["attempt_due"], SETTLED, ["attempt_due"], SETTLED, ["attempt_due"]]


# Time


def test_the_last_moment_counts_and_the_next_one_does_not(
    h: Harness, opened: tuple[StudentRef, str, str]
) -> None:
    student, attempt, token = opened
    with h.later(hours=3):
        assert save(h, student, attempt, token, item(1, "at the deadline", 2)).json["late"] == []
    with h.later(**LAST_MOMENT):
        assert save(h, student, attempt, token, item(2, "last", 3)).json["late"] == []
        assert look(h, student, attempt).json["status"] == "in_progress"
    with h.later(**OVER):
        res = save(h, student, attempt, token, item(2, "too late", 4))
        assert answer(res) == (
            200,
            {"accepted": [], "late": [2], "serverNow": "2026-11-22T06:00:30.000001Z"},
        )
        done = submit_with(h, student, attempt, token)
        assert answer(done) == (
            200,
            {"status": "auto_submitted", "finalizedAt": "2026-11-22T06:00:30.000001Z"},
        )
    now = stored(h, attempt)
    assert (now["runs"], now["answers"], now["late"]) == (1, [[1, "at the deadline"], [2, "last"]], 1)


def test_the_first_request_after_the_end_settles_the_attempt(h: Harness, room: Room) -> None:
    student = room.students[0]
    for act, expected in (
        (lambda a, _: claim(h, student, a), error(409, "attempt_closed")),
        (lambda a, t: submit_with(h, student, a, t).json["status"], "auto_submitted"),
        (lambda a, _: look(h, student, a).json["status"], "auto_submitted"),
    ):
        with h.later(**ENTER):
            attempt, token = enter(h, student, room.assign(h))
        with h.later(**OVER):
            got = act(attempt, token)
        assert (answer(got) if isinstance(got, Result) else got) == expected
        assert (stored(h, attempt)["status"], stored(h, attempt)["runs"]) == ("auto_submitted", 1)


def test_an_open_attempt_holds_the_results_back_until_its_grace_ends(h: Harness) -> None:
    w = World(h, count=2)
    aid = w.assign(dueAt=f"{DEADLINE}Z")
    done = w.do(aid, {1: "alpha"})
    still_open = w.do(aid, {}, who=1, submit=False)
    assert w.result(done, **LAST_MOMENT)["released"] is False
    assert w.result(done, **OVER)["released"] is True
    assert stored(h, still_open)["status"] == "in_progress"  # over, though nobody settled it


@pytest.mark.parametrize(("moment", "released"), [(LAST_MOMENT, False), (OVER, True)])
def test_a_correction_marks_the_score_as_changed_only_once_released(
    h: Harness, moment: dict[str, float], released: bool
) -> None:
    w = World(h, count=2)
    aid = w.assign(dueAt=f"{DEADLINE}Z")
    done = w.do(aid, {1: "one"})
    w.do(aid, {}, who=1, submit=False)
    with h.later(**(moment | {"hours": 0})):  # `correct` adds the three hours
        assert w.correct({1: ["one"]}).json == {"version": 2, "regraded": 1, "scoreChanged": 1}
    assert ("scoreUpdatedAt" in w.result(done)) is released


def test_a_stranger_gets_404_and_settles_nothing(
    h: Harness, room: Room, opened: tuple[StudentRef, str, str]
) -> None:
    _, attempt, token = opened
    before = stored(h, attempt)
    with h.later(**OVER):
        for stranger in (room.students[1], room.outsiders[0]):
            for res in (
                claim(h, stranger, attempt),
                look(h, stranger, attempt),
                look(h, stranger, attempt, "/pdf-url"),
                save(h, stranger, attempt, token, item(1, "x", 9)),
                submit_with(h, stranger, attempt, token),
            ):
                assert answer(res) == error(404, "not_found")
                assert stored(h, attempt) == before


# Grading fails


def test_failed_grading_never_stops_a_request(
    h: Harness,
    opened: tuple[StudentRef, str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    student, attempt, _ = opened
    line = f"settle failed attempt={attempt} error=ValueError"
    with h.later(**OVER), monkeypatch.context() as m:
        m.setattr(grading_run, "grade", failing_grade)
        claimed = claim(h, student, attempt)
        assert claimed.status == 200
        assert look(h, student, attempt).json["status"] == "in_progress"
        res = save(h, student, attempt, claimed.json["writerToken"], item(1, "late", 5))
        assert (res.status, res.json["late"]) == (200, [1])
        assert [r.getMessage() for r in caplog.records if r.name == "npa.grading"] == [line] * 3
        assert "typed-by-a-student" not in caplog.text
        caplog.clear()
        assert sweep_once(h.app.state.ctx) == 0
        assert f"sweep failed attempt={attempt} error=ValueError" in caplog.messages
        assert "typed-by-a-student" not in caplog.text
    now = stored(h, attempt)
    assert (now["status"], now["runs"], now["answers"], now["late"]) == ("in_progress", 0, [[1, "mine"]], 1)
    with h.later(**OVER):
        assert sweep_once(h.app.state.ctx) >= 1
    assert (stored(h, attempt)["status"], stored(h, attempt)["runs"]) == ("auto_submitted", 1)


@pytest.mark.parametrize("fails", ["grading", "keys.grading_runs", "keys.grading_items"])
def test_failed_grading_on_the_own_submit_is_500_and_leaves_the_attempt_open(
    h: Harness, opened: tuple[StudentRef, str, str], monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    student, attempt, token = opened
    client = TestClient(h.app, raise_server_exceptions=False)
    before = stored(h, attempt)
    with h.later(**ENTER):
        with monkeypatch.context() as m, broken(h, fails) if "." in fails else nullcontext():
            if fails == "grading":
                m.setattr(grading_run, "grade", failing_grade)
            res = client.post(
                f"/api/attempts/{attempt}/submit",
                json={"writerToken": token},
                headers={"cookie": student.cookie},
            )
            assert (res.status_code, res.json()) == error(500, "internal_error")
        assert stored(h, attempt) == before and before["status"] == "in_progress"
        assert save(h, student, attempt, token, item(2, "still open", 2)).json["late"] == []
        assert submit_with(h, student, attempt, token).status == 200
    assert stored(h, attempt)["runs"] == 1


# Locks: the other transaction holds the attempt row, changes it and commits while the request waits.

HOLD = "select 1 from attempts where id = %(id)s for update"
FINISH = "update attempts set status = 'submitted', finalized_at = started_at where id = %(id)s"
TAKE_OVER = "update attempts set writer_token = 'other-tab' where id = %(id)s"


def test_a_request_that_waited_sees_the_finished_attempt(
    h: Harness, room: Room, opened: tuple[StudentRef, str, str]
) -> None:
    student, attempt, token = opened
    with h.later(**ENTER):
        res = while_locked(
            h, HOLD, FINISH, {"id": attempt}, lambda: save(h, student, attempt, token, item(1, "x", 9))
        )
        assert (res.status, res.json["accepted"], res.json["late"]) == (200, [], [1])
        second, token = enter(h, student, room.assign(h))
        res = while_locked(h, HOLD, FINISH, {"id": second}, lambda: claim(h, student, second))
        assert answer(res) == error(409, "attempt_closed")
        third, token = enter(h, student, room.assign(h))
        res = while_locked(h, HOLD, FINISH, {"id": third}, lambda: submit_with(h, student, third, token))
        assert answer(res) == (200, {"status": "submitted", "finalizedAt": f"{ENTERED}Z"})
        assert stored(h, third)["runs"] == 0  # the one that finished it first stores the grade


def test_a_save_that_waited_for_a_takeover_is_refused(
    h: Harness, opened: tuple[StudentRef, str, str]
) -> None:
    student, attempt, token = opened
    with h.later(**ENTER):
        res = while_locked(
            h, HOLD, TAKE_OVER, {"id": attempt}, lambda: save(h, student, attempt, token, item(1, "x", 9))
        )
        assert answer(res) == error(409, "stale_device")
        assert answers(h, student, attempt)[1]["value"] == "mine"


# Background sweep


def test_the_server_starts_one_sweep_and_stops_it(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    def sweeps() -> int:
        return sum(t.name == "attempt-sweep" for t in threading.enumerate())

    monkeypatch.setenv("DATABASE_URL", url_for(h.db.name, "npa_app"))
    app = create_app()
    assert sweeps() == 0
    with TestClient(app):
        assert sweeps() == 1
    assert sweeps() == 0
