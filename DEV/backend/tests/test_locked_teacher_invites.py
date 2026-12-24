"""When an admin locks a teacher, that teacher's invite codes stop working until the unlock (#154)."""

from collections.abc import Callable
from itertools import count
from typing import Any

import pytest
from test_assignment_contract import answer, error, while_locked
from test_classroom_contract import DONE, NOT_FOUND, id_of, join, membership, preview, register, student_of
from test_google_auth import _student as sign_up
from test_google_auth import _ticket as ticket_for
from test_identity_contract import admin, admin_id, onboard  # noqa: F401
from test_invites_consent import World, new_invite, registration, w  # noqa: F401

from conftest import Harness, Result

BAD_CODE = error(404, "invite_invalid")  # what Google sign-up says about an unknown code
TABLES = ("users", "class_members", "consents", "sessions", "audit_log")
_n = count(1)


def rows_in(h: Harness) -> dict[str, int]:
    return {t: h.owner_rows(f"select count(*) as n from {t}")[0]["n"] for t in TABLES}  # noqa: S608


def second_class(h: Harness, w: World) -> tuple[str, str]:  # noqa: F811
    """A class nobody is in yet: its id and a code."""
    cid = h.call(w.a, "POST", "/api/classes", {"name": "Second"}).json["id"]
    return cid, new_invite(h, w.a, cid)["code"]


def google_ticket(h: Harness) -> str:
    ticket: str = ticket_for(h, f"locked-g{next(_n)}@test.local")["ticket"]
    return ticket


@pytest.fixture
def set_status(h: Harness, w: World, admin: str) -> Any:  # noqa: F811
    """Locks or unlocks teacher A the way an admin does; A is active again after the test."""
    uid = id_of(h, "a@test.local")

    def act(verb: str) -> Result:
        return h.call(admin, "POST", f"/api/admin/teachers/{uid}/{verb}")

    yield act
    h.owner_rows("update users set status = 'active' where id = %s", (uid,))


def test_codes_of_a_locked_teacher_look_unknown_until_the_unlock(
    h: Harness,
    w: World,  # noqa: F811
    set_status: Callable[[str], Result],
) -> None:
    cid, code = second_class(h, w)
    sid, _, cookie = student_of(h, w.code)
    other = h.call(w.b, "POST", "/api/classes", {"name": "B"}).json["id"]
    foreign = student_of(h, new_invite(h, w.b, other)["code"])[2]
    taken, ticket = registration(email="b@test.local"), google_ticket(h)

    def every_use(code: str) -> list[tuple[Any, Any]]:
        results = [
            preview(h, code),
            register(h, code),
            register(h, code, taken),
            join(h, cookie, code),
            join(h, foreign, code),
            onboard(h, sign_up(ticket, code)),
        ]
        return [(answer(r), dict(r.headers)) for r in results]

    assert answer(set_status("lock")) == DONE
    before = rows_in(h)
    locked = every_use(code)
    assert [a for a, _ in locked] == [NOT_FOUND] * 5 + [BAD_CODE]
    assert locked == every_use("NOPE2222")
    assert rows_in(h) == before
    # Those already in a class keep it.
    assert [c["id"] for c in h.call(cookie, "GET", "/api/classes").json] == [w.class_id]

    assert answer(set_status("unlock")) == DONE
    assert answer(preview(h, code)) == (200, {"className": "Second"})
    assert register(h, code).status == 201
    assert answer(join(h, cookie, code)) == DONE
    assert onboard(h, sign_up(ticket, code)).status == 201
    assert sid in [m for m, _, _ in membership(h, cid)]
    assert len(membership(h, cid)) == 3


def test_an_unlock_does_not_revive_expired_or_disabled_codes(
    h: Harness,
    w: World,  # noqa: F811
    set_status: Callable[[str], Result],
) -> None:
    off, short = new_invite(h, w.a, w.class_id), new_invite(h, w.a, w.class_id, 1)
    assert h.call(w.a, "POST", f"/api/invites/{off['id']}/disable").status == 204
    set_status("lock")
    set_status("unlock")
    assert answer(preview(h, off["code"])) == NOT_FOUND
    with h.later(days=2):
        assert answer(preview(h, short["code"])) == NOT_FOUND


def test_codes_of_a_pending_teacher_are_not_affected(
    h: Harness,
    w: World,  # noqa: F811
    set_status: Callable[[str], Result],
) -> None:
    """Only a lock stops codes. The app itself never gives a pending teacher any."""
    _, code = second_class(h, w)
    cookie = student_of(h, w.code)[2]
    h.owner_rows("update users set status = 'pending' where email = 'a@test.local'")
    assert preview(h, code).status == 200
    assert register(h, code).status == 201
    assert answer(join(h, cookie, code)) == DONE


@pytest.mark.parametrize("way", ["register", "join", "google"])
def test_a_lock_that_lands_first_refuses_the_student(
    h: Harness,
    w: World,  # noqa: F811
    set_status: Callable[[str], Result],
    way: str,
) -> None:
    cid, code = second_class(h, w)
    cookie, ticket = student_of(h, w.code)[2], google_ticket(h)
    requests = {
        "register": lambda: register(h, code),
        "join": lambda: join(h, cookie, code),
        "google": lambda: onboard(h, sign_up(ticket, code)),
    }
    before = rows_in(h)
    res = while_locked(
        h,
        "select status from users where id = %(id)s for update",
        "update users set status = 'locked' where id = %(id)s",
        {"id": id_of(h, "a@test.local")},
        requests[way],
    )
    assert answer(res) == (BAD_CODE if way == "google" else NOT_FOUND)
    assert rows_in(h) == before
    assert membership(h, cid) == []


@pytest.mark.parametrize("way", ["register", "join"])
def test_a_student_who_lands_first_is_in_and_the_lock_follows(
    h: Harness,
    w: World,  # noqa: F811
    set_status: Callable[[str], Result],
    way: str,
) -> None:
    cid, code = second_class(h, w)
    sid = student_of(h, w.code)[0]
    enter = {
        "register": "select app.register_student(%(code)s, %(email)s, 'x', 'Minh', false, 't', %(now)s)",
        "join": "select set_config('app.user_id', %(sid)s, true), app.join_class(%(code)s, %(now)s)",
    }
    params = {"code": code, "email": f"first{next(_n)}@test.local", "sid": sid, "now": h.now}
    res = while_locked(h, enter[way], "select 1", params, lambda: set_status("lock"))
    assert answer(res) == DONE
    assert len(membership(h, cid)) == 1
    assert answer(preview(h, code)) == NOT_FOUND
