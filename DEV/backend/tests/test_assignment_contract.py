"""What the assignment API promises: exact JSON, which error wins, locks, audit and one transaction."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Thread
from time import monotonic, sleep
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from m3_helpers import StudentRef, make_class_with_students
from test_assignments import DUE, OPEN, Room, create, start_attempt

from conftest import Harness, Result

EARLY = "2026-11-22T10:00:00Z"
SENT = "select action, before, after from audit_log where entity_id = %s order by created_at, id"


@pytest.fixture(scope="module")
def room(h: Harness) -> Room:
    return Room(h)


def patch(h: Harness, room: Room, assignment_id: str, **changes: Any) -> Result:
    return h.call(room.cookie, "PATCH", f"/api/assignments/{assignment_id}", changes)


def cancel(h: Harness, room: Room, assignment_id: str) -> Result:
    return h.call(room.cookie, "POST", f"/api/assignments/{assignment_id}/cancel")


def answer(res: Result) -> tuple[int, Any]:
    return res.status, res.json


def error(status: int, code: str) -> tuple[int, dict[str, str]]:
    return status, {"error": code}


def test_teacher_json(h: Harness, room: Room) -> None:
    made = create(h, room)
    aid = made.json["id"]
    expected = {
        "id": aid,
        "testId": room.test_id,
        "testTitle": "M3 test",
        "classId": room.class_id,
        "className": "M3 class",
        "opensAt": made.json["opensAt"],
        "dueAt": made.json["dueAt"],
        "maxAttempts": 1,
        "mode": "exam",
        "releasePolicy": "after_submit",
        "releaseAt": None,
        "cancelledAt": None,
        "createdAt": made.json["createdAt"],
        "isTrial": False,
        "recipientCount": 2,
        "status": "upcoming",
    }
    assert answer(made) == (201, expected)
    assert list(made.json) == list(expected)
    assert next(a for a in h.call(room.cookie, "GET", "/api/assignments").json if a["id"] == aid) == expected
    start_attempt(h, aid, room.students[0])
    h.owner_rows(
        """insert into late_answers (attempt_id, teacher_id, question_number, value)
           select id, teacher_id, 2, 'late' from attempts where assignment_id = %s""",
        (aid,),
    )
    one = h.call(room.cookie, "GET", f"/api/assignments/{aid}").json
    students = {s["id"]: s for s in one.pop("students")}
    assert one == expected
    first, second = room.students
    assert students == {
        str(first.id): {
            "id": str(first.id),
            "name": first.email.split("@")[0],
            "state": "in_progress",
            "attempts": 1,
            "lateCount": 1,
            "late": [{"number": 2, "value": "late"}],
        },
        str(second.id): {
            "id": str(second.id),
            "name": second.email.split("@")[0],
            "state": "not_started",
            "attempts": 0,
            "lateCount": 0,
            "late": [],
        },
    }


def test_student_json(h: Harness, room: Room) -> None:
    student = room.students[0]
    made = create(h, room).json
    aid = made["id"]

    def mine() -> Any:
        return next(a for a in h.call(student.cookie, "GET", "/api/my/assignments").json if a["id"] == aid)

    expected = {
        "id": aid,
        "className": "M3 class",
        "opensAt": made["opensAt"],
        "dueAt": made["dueAt"],
        "maxAttempts": 1,
        "mode": "exam",
        "attemptsUsed": 0,
        "inProgress": False,
        "latestAttemptId": None,
        "status": "upcoming",
        "testTitle": "M3 test",
        "durationMinutes": 60,
    }
    assert mine() == expected
    assert list(mine()) == list(expected)
    start_attempt(h, aid, student)
    attempt = str(h.owner_rows("select id from attempts where assignment_id = %s", (aid,))[0]["id"])
    used = {"attemptsUsed": 1, "inProgress": True, "latestAttemptId": attempt}
    assert mine() == expected | used
    assert cancel(h, room, aid).status == 409


def test_the_first_failing_check_decides_the_error_on_create(h: Harness, room: Room) -> None:
    """Every request is wrong in all the ways listed after it, too."""
    draft = h.call(
        room.cookie,
        "POST",
        "/api/tests",
        {"title": "Draft", "sourceType": "self_authored", "testType": "course", "durationMinutes": 30},
    ).json["id"]
    archived = h.call(room.cookie, "POST", "/api/classes", {"name": "Gone"}).json["id"]
    assert h.call(room.cookie, "POST", f"/api/classes/{archived}/archive").status == 204
    empty = h.call(room.cookie, "POST", "/api/classes", {"name": "Empty"}).json["id"]
    outsider = [str(room.outsiders[0].id)]
    bad: dict[str, Any] = {"dueAt": OPEN, "maxAttempts": 2, "releasePolicy": "after_submit"}
    nowhere = str(uuid4())

    def made(**extra: Any) -> tuple[int, Any]:
        return answer(create(h, room, **(bad | extra)))

    assert made(testId=nowhere, classId=archived, studentIds=[]) == error(404, "not_found")
    assert made(testId=draft, classId=nowhere, studentIds=[]) == error(404, "not_found")
    assert made(testId=draft, classId=archived, studentIds=[]) == error(409, "class_archived")
    assert made(testId=draft, studentIds=[]) == error(409, "test_not_published")
    assert made(studentIds=[]) == error(400, "no_students")
    assert made(classId=empty) == error(400, "no_students")
    assert made(studentIds=outsider) == error(400, "invalid_student")
    assert made() == error(400, "invalid_input")
    assert made(dueAt=DUE) == error(409, "invalid_release")


@pytest.fixture
def left(h: Harness, room: Room) -> tuple[str, StudentRef, StudentRef]:
    """A class, a student still in it and one the teacher removed."""
    class_id, (stays, gone) = make_class_with_students(h, room.cookie, 2)
    assert h.call(room.cookie, "DELETE", f"/api/classes/{class_id}/members/{gone.id}").status == 204
    return class_id, stays, gone


def test_the_whole_class_leaves_out_a_removed_student(
    h: Harness, room: Room, left: tuple[str, StudentRef, StudentRef]
) -> None:
    class_id, stays, _ = left
    made = create(h, room, classId=class_id)
    assert (made.status, made.json["recipientCount"]) == (201, 1)
    one = h.call(room.cookie, "GET", f"/api/assignments/{made.json['id']}").json
    assert [s["id"] for s in one["students"]] == [str(stays.id)]


def test_a_removed_student_cannot_be_chosen(
    h: Harness, room: Room, left: tuple[str, StudentRef, StudentRef]
) -> None:
    class_id, stays, gone = left
    res = create(h, room, classId=class_id, studentIds=[str(stays.id), str(gone.id)])
    assert answer(res) == error(400, "invalid_student")


def test_the_first_failing_check_decides_the_error_on_change(h: Harness, room: Room) -> None:
    nowhere = str(uuid4())
    assert answer(patch(h, room, nowhere, dueAt=OPEN)) == error(404, "not_found")
    assert answer(cancel(h, room, nowhere)) == error(404, "not_found")
    aid = create(h, room).json["id"]
    assert answer(patch(h, room, aid, dueAt=OPEN, maxAttempts=2)) == error(400, "invalid_input")
    assert answer(patch(h, room, aid, maxAttempts=2)) == error(409, "invalid_release")
    assert answer(patch(h, room, aid, dueAt=None)) == error(400, "invalid_input")
    start_attempt(h, aid, room.students[0])
    assert answer(patch(h, room, aid, dueAt=OPEN)) == error(409, "assignment_started")
    h.owner_rows("update assignments set cancelled_at = %s where id = %s", (h.now, aid))
    assert answer(patch(h, room, aid, dueAt=OPEN)) == error(409, "assignment_cancelled")


def test_cancelling_twice_is_not_an_error_and_is_recorded_once(h: Harness, room: Room) -> None:
    aid = create(h, room).json["id"]
    assert answer(cancel(h, room, aid)) == (204, None)
    first = h.call(room.cookie, "GET", f"/api/assignments/{aid}").json["cancelledAt"]
    with h.later(minutes=5):
        assert answer(cancel(h, room, aid)) == (204, None)
    assert h.call(room.cookie, "GET", f"/api/assignments/{aid}").json["cancelledAt"] == first
    assert [(r["action"], r["before"], r["after"]) for r in h.owner_rows(SENT, (aid,))][1:] == [
        ("assignment.cancel", None, None)
    ]


def test_a_change_keeps_what_was_not_sent(h: Harness, room: Room) -> None:
    solo = [str(room.students[0].id)]
    before = create(h, room, studentIds=solo, releasePolicy="scheduled", releaseAt=EARLY).json
    aid = before["id"]
    after = patch(h, room, aid, mode="practice")
    assert answer(after) == (200, before | {"mode": "practice"})
    assert after.json["releaseAt"] is not None
    assert answer(patch(h, room, aid, releaseAt=None)) == error(400, "invalid_input")
    assert answer(patch(h, room, aid, releasePolicy="after_last", releaseAt=EARLY)) == error(
        400, "invalid_input"
    )
    # Leaving the scheduled policy drops its time.
    left = patch(h, room, aid, releasePolicy="after_last")
    assert answer(left) == (200, after.json | {"releasePolicy": "after_last", "releaseAt": None})
    assert answer(patch(h, room, aid, releasePolicy="scheduled")) == error(400, "invalid_input")


def test_audit_of_create_and_change(h: Harness, room: Room) -> None:
    aid = create(h, room).json["id"]
    assert patch(h, room, aid, maxAttempts=2, releasePolicy="after_last", dueAt=EARLY).status == 200
    made, changed = h.owner_rows(SENT, (aid,))
    assert made == {
        "action": "assignment.create",
        "before": None,
        "after": {"testId": room.test_id, "classId": room.class_id, "recipients": 2},
    }
    stored = h.owner_rows("select opens_at, due_at from assignments where id = %s", (aid,))[0]
    assert changed["action"] == "assignment.update"
    assert {k: v for k, v in changed["before"].items() if k not in ("opens_at", "due_at")} == {
        "max_attempts": "1",
        "mode": "exam",
        "release_policy": "after_submit",
        "release_at": "None",
    }
    assert changed["after"] == {
        "opens_at": str(stored["opens_at"]),
        "due_at": "2026-11-22 10:00:00+00:00",
        "max_attempts": "2",
        "mode": "exam",
        "release_policy": "after_last",
        "release_at": "None",
    }


@contextmanager
def broken(h: Harness, table: str) -> Iterator[None]:
    """Every insert into the table fails."""
    h.owner_rows(
        "create or replace function public.test_broken() returns trigger language plpgsql as"
        " $$ begin raise exception 'test_broken'; end $$"
    )
    h.owner_rows(f"create trigger test_broken after insert on {table} execute function public.test_broken()")
    try:
        yield
    finally:
        h.owner_rows(f"drop trigger test_broken on {table}")


@pytest.mark.parametrize("table", ["assignment_recipients", "explain_jobs", "audit_log"])
def test_when_one_step_fails_nothing_is_written(h: Harness, room: Room, table: str) -> None:
    tables = ("assignments", "assignment_recipients", "explain_jobs", "audit_log")

    def counts() -> dict[str, int]:
        return {t: h.owner_rows(f"select count(*) as n from {t}")[0]["n"] for t in tables}

    h.owner_rows("delete from explain_jobs")
    client = TestClient(h.app, raise_server_exceptions=False)
    headers = {"cookie": room.cookie}
    before = counts()
    with broken(h, table):
        res = client.post("/api/assignments", json=room.body(), headers=headers)
        assert (res.status_code, res.json()) == error(500, "internal_error")
        assert counts() == before
    assert create(h, room).status == 201
    assert counts() == {
        "assignments": before["assignments"] + 1,
        "assignment_recipients": before["assignment_recipients"] + 2,
        "explain_jobs": 1,
        "audit_log": before["audit_log"] + 1,
    }


def while_locked(
    h: Harness, lock: str, change: str, params: dict[str, Any], request: Callable[[], Result]
) -> Result:
    """Sends the request while another transaction holds the lock; that one commits its change first."""
    out: list[Result] = []
    thread = Thread(target=lambda: out.append(request()), daemon=True)
    with psycopg.connect(h.db.url) as other:
        other.execute(lock.encode(), params)
        thread.start()
        until = monotonic() + 10
        while not h.owner_rows(
            "select 1 from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'"
        ):
            assert monotonic() < until, "the request did not wait for the lock"
            sleep(0.01)
        other.execute(change.encode(), params)
    thread.join(10)
    return out[0]


@pytest.mark.parametrize("action", ["change", "cancel"])
def test_a_student_who_starts_first_wins(h: Harness, room: Room, action: str) -> None:
    aid = create(h, room).json["id"]
    res = while_locked(
        h,
        "select 1 from assignments where id = %(id)s for update",
        """insert into attempts (assignment_id, teacher_id, student_id, number, mode, started_at, deadline_at)
           select id, teacher_id, %(student)s, 1, 'exam', opens_at, due_at from assignments
           where id = %(id)s""",
        {"id": aid, "student": room.students[0].id},
        lambda: patch(h, room, aid, mode="practice") if action == "change" else cancel(h, room, aid),
    )
    assert answer(res) == error(409, "assignment_started")


def test_a_class_archived_first_gets_no_assignment(h: Harness, room: Room) -> None:
    cls = h.call(room.cookie, "POST", "/api/classes", {"name": "Closing"}).json["id"]
    res = while_locked(
        h,
        "select 1 from classes where id = %(id)s for update",
        "update classes set status = 'archived' where id = %(id)s",
        {"id": cls},
        lambda: create(h, room, classId=cls),
    )
    assert answer(res) == error(409, "class_archived")
