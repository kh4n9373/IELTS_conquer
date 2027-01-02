"""What classes and invites promise: exact answers, who sees what, which error wins, locks, transactions
and audit. A mistake here shows one teacher's students to another."""

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import count
from typing import Any
from uuid import UUID

import pytest
from test_assignment_contract import answer, error, while_locked
from test_identity_contract import NO_ID, Trace, crashing, ran, without  # noqa: F401
from test_invites_consent import World, enrolled, new_invite, registration, w  # noqa: F401

from conftest import PASSWORD, Harness, Result

NOT_FOUND = error(404, "not_found")
ARCHIVED = error(409, "class_archived")
DONE = (204, None)
TERMS = "draft-2026-11"
_n = count(1)


def new_class(h: Harness, cookie: str, name: str = "Lop") -> dict[str, Any]:
    res = h.call(cookie, "POST", "/api/classes", {"name": name})
    assert res.status == 201
    made: dict[str, Any] = res.json
    return made


def detail(h: Harness, cookie: str, class_id: str) -> Any:
    return h.call(cookie, "GET", f"/api/classes/{class_id}").json


def archive(h: Harness, cookie: str, class_id: str) -> Result:
    return h.call(cookie, "POST", f"/api/classes/{class_id}/archive")


def rename(h: Harness, cookie: str, class_id: str, name: Any = "New") -> Result:
    return h.call(cookie, "PATCH", f"/api/classes/{class_id}", {"name": name})


def invite(h: Harness, cookie: str, class_id: str, days: Any = 7) -> Result:
    return h.call(cookie, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": days})


def disable(h: Harness, cookie: str, invite_id: str) -> Result:
    return h.call(cookie, "POST", f"/api/invites/{invite_id}/disable")


def remove(h: Harness, cookie: str, class_id: str, student_id: str) -> Result:
    return h.call(cookie, "DELETE", f"/api/classes/{class_id}/members/{student_id}")


def preview(h: Harness, code: str) -> Result:
    return h.call(None, "GET", f"/api/invites/{code}")


def register(h: Harness, code: str, body: dict[str, Any] | None = None) -> Result:
    return h.call(None, "POST", f"/api/invites/{code}/register", body or registration())


def join(h: Harness, cookie: str, code: str) -> Result:
    return h.call(cookie, "POST", f"/api/invites/{code}/join")


def student_of(h: Harness, code: str) -> tuple[str, str, str]:
    """A new student: id, email, cookie."""
    body = registration()
    res = register(h, code, body)
    assert res.status == 201
    return res.json["id"], body["email"], h.login(body["email"])


def id_of(h: Harness, email: str) -> UUID:
    found: UUID = h.owner_rows("select id from users where email = %s", (email,))[0]["id"]
    return found


def log(h: Harness, *entities: Any) -> list[tuple[Any, ...]]:
    """Every audit entry about these ids: action, entity, actor, tenant, before, after."""
    rows = h.owner_rows(
        """select action, entity, actor_id, teacher_id, before, after from audit_log
           where entity_id = any(%s) order by created_at, id""",
        ([str(e) for e in entities],),
    )
    return [tuple(r.values()) for r in rows]


def membership(h: Harness, class_id: str) -> list[tuple[str, Any, Any]]:
    rows = h.owner_rows(
        "select student_id, joined_at, removed_at from class_members where class_id = %s order by joined_at",
        (class_id,),
    )
    return [(str(r["student_id"]), r["joined_at"], r["removed_at"]) for r in rows]


def users(h: Harness, email: str) -> list[dict[str, Any]]:
    return h.owner_rows("select * from users where email = %s", (email,))


@pytest.fixture(scope="module")
def a_id(h: Harness, w: World) -> UUID:  # noqa: F811
    return id_of(h, "a@test.local")


# ---- Exact answers, and who sees what ----


def test_class_json(h: Harness, w: World, a_id: UUID) -> None:  # noqa: F811
    made = new_class(h, w.a, "  Lop 1 ")
    cid = made["id"]
    [row] = h.owner_rows("select * from classes where id = %s", (cid,))
    assert (row["teacher_id"], row["name"], row["status"]) == (a_id, "Lop 1", "active")
    expected = {"id": cid, "name": "Lop 1", "status": "active", "createdAt": made["createdAt"]}
    assert made == expected
    assert list(made) == list(expected)
    assert datetime.fromisoformat(made["createdAt"]) == row["created_at"]

    renamed = rename(h, w.a, cid, " Lop 2 ")
    expected["name"] = "Lop 2"
    assert answer(renamed) == (200, expected)
    assert list(renamed.json) == list(expected)
    teacher_expected = {**expected, "myRole": "owner"}
    assert next(c for c in h.call(w.a, "GET", "/api/classes").json if c["id"] == cid) == teacher_expected

    code = new_invite(h, w.a, cid)
    sid, email, cookie = student_of(h, code["code"])
    [(_, joined, _)] = membership(h, cid)
    full = h.call(w.a, "GET", f"/api/classes/{cid}")
    [member] = full.json["members"]
    assert answer(full) == (200, {**teacher_expected, "members": [member], "invites": [code]})
    assert list(full.json) == ["id", "name", "status", "createdAt", "myRole", "members", "invites"]
    assert member == {
        "id": sid,
        "email": email,
        "displayName": "Minh",
        "avatarUrl": None,
        "joinedAt": member["joinedAt"],
        "permissions": [],
    }
    assert list(member) == ["id", "email", "displayName", "avatarUrl", "joinedAt", "permissions"]
    assert datetime.fromisoformat(member["joinedAt"]) == joined

    # The student gets the class plus their own permissions: no key for members or invites.
    student_expected = {**expected, "myPermissions": []}
    seen = h.call(cookie, "GET", f"/api/classes/{cid}")
    assert answer(seen) == (200, student_expected)
    assert answer(h.call(cookie, "GET", "/api/classes")) == (200, [student_expected])


def test_invite_json(h: Harness, w: World, a_id: UUID) -> None:  # noqa: F811
    cid = new_class(h, w.a)["id"]
    made = invite(h, w.a, cid, 90)
    assert made.status == 201
    assert list(made.json) == ["id", "code", "expiresAt"]
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{8}", made.json["code"])
    expires = h.now + timedelta(days=90)
    assert datetime.fromisoformat(made.json["expiresAt"]) == expires
    [row] = h.owner_rows("select * from invites where id = %s", (made.json["id"],))
    assert (str(row["class_id"]), row["teacher_id"], row["code"], row["expires_at"], row["disabled_at"]) == (
        cid,
        a_id,
        made.json["code"],
        expires,
        None,
    )
    assert invite(h, w.a, cid).json["code"] != made.json["code"]


def test_a_teacher_sees_only_their_own_classes_newest_first(h: Harness, w: World) -> None:  # noqa: F811
    h.create_user("order@test.local", "teacher")
    cookie = h.login("order@test.local")
    assert answer(h.call(cookie, "GET", "/api/classes")) == (200, [])
    first, second, third = (new_class(h, cookie, name)["id"] for name in "123")
    # Archived classes stay in the list, and the order is by time alone.
    archive(h, cookie, third)
    h.owner_rows("update classes set created_at = now() + interval '1 day' where id = %s", (first,))
    found = h.call(cookie, "GET", "/api/classes").json
    assert [(c["id"], c["status"]) for c in found] == [
        (first, "active"),
        (third, "archived"),
        (second, "active"),
    ]


def test_a_student_sees_only_the_classes_they_are_in_newest_first(h: Harness, w: World) -> None:  # noqa: F811
    old, new, other = (new_class(h, w.a, name)["id"] for name in ("old", "new", "other"))
    codes = {cid: new_invite(h, w.a, cid)["code"] for cid in (old, new, other)}
    sid, _, cookie = student_of(h, codes[new])
    join(h, cookie, codes[old])
    archive(h, w.a, old)
    found = h.call(cookie, "GET", "/api/classes").json
    assert [(c["id"], c["status"]) for c in found] == [(new, "active"), (old, "archived")]
    assert detail(h, cookie, old) == found[1]
    assert answer(h.call(cookie, "GET", f"/api/classes/{other}")) == NOT_FOUND
    # Out of the class, out of sight, for that class only.
    assert remove(h, w.a, new, sid).status == 204
    assert answer(h.call(cookie, "GET", f"/api/classes/{new}")) == NOT_FOUND
    assert [c["id"] for c in h.call(cookie, "GET", "/api/classes").json] == [old]


def test_a_class_shows_its_present_members_in_order_of_joining(h: Harness, w: World) -> None:  # noqa: F811
    cid, other = new_class(h, w.a)["id"], new_class(h, w.a)["id"]
    code, elsewhere = new_invite(h, w.a, cid)["code"], new_invite(h, w.a, other)["code"]
    one, two, gone = (student_of(h, code)[0] for _ in range(3))
    student_of(h, elsewhere)
    remove(h, w.a, cid, gone)
    assert [m["id"] for m in detail(h, w.a, cid)["members"]] == [one, two]
    h.owner_rows(
        "update class_members set joined_at = now() + interval '1 day' "
        "where class_id = %s and student_id = %s",
        (cid, one),
    )
    assert [m["id"] for m in detail(h, w.a, cid)["members"]] == [two, one]


def test_class_members_and_teachers_return_avatar_url(h: Harness, w: World, a_id: UUID) -> None:  # noqa: F811
    cid = new_class(h, w.a, "Avatar Class")["id"]
    code = new_invite(h, w.a, cid)["code"]
    with_pic, _, student_cookie = student_of(h, code)
    no_pic, _, _ = student_of(h, code)

    co_email = "co-avatar@test.local"
    co_id = h.create_user(co_email, "teacher")
    teacher_avatar = "https://lh3.googleusercontent.com/a/teacher-avatar=s96-c"
    student_avatar = "https://lh3.googleusercontent.com/a/student-avatar=s96-c"
    h.owner_rows("update users set avatar_url = %s where id = %s", (student_avatar, with_pic))
    h.owner_rows("update users set avatar_url = %s where id = %s", (teacher_avatar, co_id))
    assert h.call(w.a, "POST", f"/api/classes/{cid}/teachers", {"email": co_email}).status == 201

    members = detail(h, w.a, cid)["members"]
    by_member = {m["id"]: m["avatarUrl"] for m in members}
    assert by_member == {with_pic: student_avatar, no_pic: None}

    for cookie in (w.a, student_cookie):
        res = h.call(cookie, "GET", f"/api/classes/{cid}/teachers")
        assert res.status == 200
        by_teacher = {t["id"]: t["avatarUrl"] for t in res.json}
        assert by_teacher == {str(a_id): None, str(co_id): teacher_avatar}


def test_a_class_shows_its_usable_invites_newest_first(h: Harness, w: World) -> None:  # noqa: F811
    cid, other = new_class(h, w.a)["id"], new_class(h, w.a)["id"]
    new_invite(h, w.a, other)
    short, first, off, last = (new_invite(h, w.a, cid, days) for days in (1, 7, 7, 7))
    disable(h, w.a, off["id"])
    assert detail(h, w.a, cid)["invites"] == [last, first, short]
    with h.later(days=1, microseconds=-1):
        assert detail(h, w.a, cid)["invites"] == [last, first, short]
    with h.later(days=1):
        assert detail(h, w.a, cid)["invites"] == [last, first]
    h.owner_rows("update invites set created_at = now() + interval '1 day' where id = %s", (first["id"],))
    assert detail(h, w.a, cid)["invites"] == [first, last, short]


def test_another_teacher_and_their_student_find_nothing(h: Harness, w: World) -> None:  # noqa: F811
    cid = new_class(h, w.a, "Private")["id"]
    made = new_invite(h, w.a, cid)
    sid = student_of(h, made["code"])[0]
    b_class = new_class(h, w.b)["id"]
    stranger = student_of(h, new_invite(h, w.b, b_class)["code"])[2]
    before = (detail(h, w.a, cid), log(h, cid, made["id"]), membership(h, cid))
    for res in (
        h.call(w.b, "GET", f"/api/classes/{cid}"),
        rename(h, w.b, cid),
        archive(h, w.b, cid),
        remove(h, w.b, cid, sid),
        remove(h, w.b, b_class, sid),
        invite(h, w.b, cid),
        disable(h, w.b, made["id"]),
        h.call(stranger, "GET", f"/api/classes/{cid}"),
    ):
        assert answer(res) == NOT_FOUND
    for who in (w.b, stranger):
        assert cid not in [c["id"] for c in h.call(who, "GET", "/api/classes").json]
    assert (detail(h, w.a, cid), log(h, cid, made["id"]), membership(h, cid)) == before


def test_what_does_not_exist_is_404(h: Harness, w: World) -> None:  # noqa: F811
    for res in (
        h.call(w.a, "GET", f"/api/classes/{NO_ID}"),
        rename(h, w.a, NO_ID),
        archive(h, w.a, NO_ID),
        remove(h, w.a, NO_ID, NO_ID),
        remove(h, w.a, w.class_id, NO_ID),
        invite(h, w.a, NO_ID),
        disable(h, w.a, NO_ID),
    ):
        assert answer(res) == NOT_FOUND
    assert log(h, NO_ID) == []


def test_bad_input_is_400_before_anything_is_looked_up(h: Harness, w: World) -> None:  # noqa: F811
    bad = error(400, "invalid_input")
    for name in ("", "   ", "n" * 121, "a\0", 5, None):
        assert answer(h.call(w.a, "POST", "/api/classes", {"name": name})) == bad
        assert answer(rename(h, w.a, NO_ID, name)) == bad
    for days in (0, 91, "7", 7.5, True, None):
        assert answer(invite(h, w.a, NO_ID, days)) == bad
    assert [invite(h, w.a, w.class_id, days).status for days in (1, 90)] == [201, 201]
    assert new_class(h, w.a, "n" * 120)["name"] == "n" * 120
    for res in (
        h.call(w.a, "GET", "/api/classes/x"),
        archive(h, w.a, "x"),
        remove(h, w.a, "x", NO_ID),
        remove(h, w.a, NO_ID, "x"),
        invite(h, w.a, "x"),
        disable(h, w.a, "x"),
        preview(h, "%20"),
        preview(h, "A" * 33),
        register(h, "A" * 33),
        join(h, enrolled(h, w)[2], "A" * 33),
    ):
        assert answer(res) == bad


# ---- Archive, rename, remove, disable: effect, audit, locks ----


def test_an_archived_class_can_be_read_but_not_renamed_or_invited_to(
    h: Harness,
    w: World,  # noqa: F811
    a_id: UUID,
) -> None:
    kept, cid = new_class(h, w.a, "Kept")["id"], new_class(h, w.a, "Old")["id"]
    made = new_invite(h, w.a, cid)
    sid, _, cookie = student_of(h, made["code"])
    before = detail(h, w.a, cid)
    assert answer(archive(h, w.a, cid)) == DONE
    record = log(h, cid)
    assert record[1:] == [("class.archive", "class", a_id, a_id, None, None)]
    assert answer(archive(h, w.a, cid)) == DONE
    assert answer(rename(h, w.a, cid)) == ARCHIVED
    assert answer(invite(h, w.a, cid)) == ARCHIVED
    assert log(h, cid) == record
    assert detail(h, w.a, cid) == before | {"status": "archived"}
    assert detail(h, w.a, kept)["status"] == "active"
    # Its codes stop working, but disabling one and removing a student still do.
    assert answer(preview(h, made["code"])) == NOT_FOUND
    assert answer(disable(h, w.a, made["id"])) == DONE
    assert answer(remove(h, w.a, cid, sid)) == DONE
    assert detail(h, w.a, cid) == before | {"status": "archived", "members": [], "invites": []}
    assert answer(h.call(cookie, "GET", f"/api/classes/{cid}")) == NOT_FOUND


def test_a_rename_changes_one_class_and_is_always_recorded(
    h: Harness,
    w: World,  # noqa: F811
    a_id: UUID,
) -> None:
    kept, cid = new_class(h, w.a, "Kept")["id"], new_class(h, w.a, "One")["id"]
    assert rename(h, w.a, cid, "Two").status == 200
    assert rename(h, w.a, cid, "Two").status == 200
    assert detail(h, w.a, kept)["name"] == "Kept"
    who = ("class", a_id, a_id)
    assert log(h, cid) == [
        ("class.create", *who, None, {"name": "One"}),
        ("class.update", *who, {"name": "One"}, {"name": "Two"}),
        ("class.update", *who, {"name": "Two"}, {"name": "Two"}),
    ]


def test_a_removed_student_keeps_the_record_and_may_come_back(
    h: Harness,
    w: World,  # noqa: F811
    a_id: UUID,
) -> None:
    cid, second = new_class(h, w.a)["id"], new_class(h, w.a)["id"]
    code = new_invite(h, w.a, cid)["code"]
    sid, _, cookie = student_of(h, code)
    stays = student_of(h, code)[0]
    join(h, cookie, new_invite(h, w.a, second)["code"])
    joined = {s: at for s, at, _ in membership(h, cid)}
    start = len(log(h, cid))
    assert answer(remove(h, w.a, second, stays)) == NOT_FOUND
    assert answer(remove(h, w.a, cid, sid)) == DONE
    with h.later(hours=1):
        assert answer(remove(h, w.a, cid, sid)) == NOT_FOUND
    assert membership(h, cid) == [(sid, joined[sid], h.now), (stays, joined[stays], None)]
    assert [m["id"] for m in detail(h, w.a, second)["members"]] == [sid]
    who = ("class", a_id, a_id)
    assert log(h, cid)[start:] == [("class.remove_student", *who, None, {"studentId": sid})]

    with h.later(hours=2):
        back = h.now
        assert answer(join(h, cookie, code)) == DONE
    # The same row again, with the new time; joining is not recorded.
    assert sorted(membership(h, cid)) == sorted([(sid, back, None), (stays, joined[stays], None)])
    assert len(log(h, cid)) == start + 1
    assert remove(h, w.a, cid, sid).status == 204


def test_an_invite_is_disabled_once_and_its_code_is_never_recorded(
    h: Harness,
    w: World,  # noqa: F811
    a_id: UUID,
) -> None:
    cid = new_class(h, w.a)["id"]
    made, kept = new_invite(h, w.a, cid, 1), new_invite(h, w.a, cid)
    who = ("invite", a_id, a_id)
    created = ("invite.create", *who, None, {"classId": cid})
    assert log(h, made["id"]) == [created]
    with h.later(days=2):  # expired, and can still be disabled
        at = h.now
        assert answer(disable(h, w.a, made["id"])) == DONE
    assert answer(disable(h, w.a, made["id"])) == DONE
    assert log(h, made["id"]) == [created, ("invite.disable", *who, None, None)]
    rows = h.owner_rows("select id, disabled_at from invites where class_id = %s", (cid,))
    assert {str(r["id"]): r["disabled_at"] for r in rows} == {made["id"]: at, kept["id"]: None}
    everything = str(h.owner_rows("select * from audit_log"))
    assert made["id"] in everything
    assert made["code"] not in everything and kept["code"] not in everything


@pytest.mark.parametrize(
    ("request_", "expected"),
    [(rename, ARCHIVED), (invite, ARCHIVED), (archive, DONE)],
    ids=["rename", "invite", "archive"],
)
def test_the_class_is_locked_before_its_status_is_read(
    h: Harness,
    w: World,  # noqa: F811
    request_: Callable[..., Result],
    expected: Any,
) -> None:
    cid = new_class(h, w.a, "Race")["id"]
    start = log(h, cid)
    res = while_locked(
        h,
        "select 1 from classes where id = %(id)s for update",
        "update classes set status = 'archived' where id = %(id)s",
        {"id": cid},
        lambda: request_(h, w.a, cid),
    )
    assert answer(res) == expected
    assert log(h, cid) == start
    after = detail(h, w.a, cid)
    assert (after["name"], after["status"], after["invites"]) == ("Race", "archived", [])


def test_a_rename_records_the_name_it_replaced(h: Harness, w: World) -> None:  # noqa: F811
    cid = new_class(h, w.a, "One")["id"]
    res = while_locked(
        h,
        "select 1 from classes where id = %(id)s for update",
        "update classes set name = 'Two' where id = %(id)s",
        {"id": cid},
        lambda: rename(h, w.a, cid, "Three"),
    )
    assert res.json["name"] == "Three"
    assert log(h, cid)[-1][-2:] == ({"name": "Two"}, {"name": "Three"})


def test_two_disables_at_once_are_recorded_once(h: Harness, w: World) -> None:  # noqa: F811
    made = new_invite(h, w.a, w.class_id)
    start = log(h, made["id"])
    res = while_locked(
        h,
        "select 1 from invites where id = %(id)s for update",
        "update invites set disabled_at = '2026-11-01Z' where id = %(id)s",
        {"id": made["id"]},
        lambda: disable(h, w.a, made["id"]),
    )
    assert answer(res) == DONE
    assert log(h, made["id"]) == start
    [row] = h.owner_rows("select disabled_at from invites where id = %s", (made["id"],))
    assert row["disabled_at"].isoformat().startswith("2026-11-01")


def test_two_removals_at_once_remove_once(h: Harness, w: World) -> None:  # noqa: F811
    cid = new_class(h, w.a)["id"]
    sid = student_of(h, new_invite(h, w.a, cid)["code"])[0]
    start = log(h, cid)
    res = while_locked(
        h,
        "select 1 from class_members where class_id = %(c)s and student_id = %(s)s for update",
        "update class_members set removed_at = '2026-11-01Z' where class_id = %(c)s and student_id = %(s)s",
        {"c": cid, "s": sid},
        lambda: remove(h, w.a, cid, sid),
    )
    assert answer(res) == NOT_FOUND
    assert log(h, cid) == start


# ---- Codes: preview, register, join ----


def test_every_code_that_does_not_work_looks_the_same(h: Harness, w: World) -> None:  # noqa: F811
    cid, closed = new_class(h, w.a, "Codes")["id"], new_class(h, w.a)["id"]
    good, expired, off = new_invite(h, w.a, cid, 2), new_invite(h, w.a, cid, 1), new_invite(h, w.a, cid, 2)
    shut = new_invite(h, w.a, closed, 2)
    disable(h, w.a, off["id"])
    archive(h, w.a, closed)
    cookie = enrolled(h, w)[2]
    with h.later(days=1, microseconds=-1):
        assert answer(preview(h, expired["code"])) == (200, {"className": "Codes"})
    with h.later(days=1):
        for code in (expired["code"], off["code"], shut["code"], "NOPE2222"):
            body = registration()
            for res in (preview(h, code), register(h, code, body), join(h, cookie, code)):
                assert answer(res) == NOT_FOUND
                assert "set-cookie" not in res.headers
            assert users(h, body["email"]) == []
        assert answer(preview(h, good["code"])) == (200, {"className": "Codes"})
    assert membership(h, cid) == membership(h, closed) == []


def test_codes_may_be_typed_in_lower_case_with_spaces(h: Harness, w: World) -> None:  # noqa: F811
    cid = new_class(h, w.a, "Typed")["id"]
    typed = f"%20{new_invite(h, w.a, cid)['code'].lower()}%20"
    assert answer(preview(h, typed)) == (200, {"className": "Typed"})
    sid = student_of(h, typed)[0]
    other, _, cookie = student_of(h, w.code)
    assert answer(join(h, cookie, typed)) == DONE
    assert {m["id"] for m in detail(h, w.a, cid)["members"]} == {sid, other}


@pytest.mark.parametrize("ai", [True, False])
def test_what_registering_stores(h: Harness, w: World, a_id: UUID, ai: bool) -> None:  # noqa: F811
    cid = new_class(h, w.a)["id"]
    made = new_invite(h, w.a, cid)
    email = f"New.Kid{next(_n)}@Test.local"
    consents = {"core_learning": True, "ai_processing": ai}
    records = h.owner_rows("select count(*) from audit_log")
    # A teacher or a role sent along is ignored.
    extra = {"role": "teacher", "teacherId": str(id_of(h, "b@test.local"))}
    res = register(
        h, made["code"], registration(email=f" {email} ", displayName=" An ", consents=consents, **extra)
    )
    uid = res.json["id"]
    assert answer(res) == (201, {"id": uid})
    assert "set-cookie" not in res.headers  # they sign in themselves
    [row] = users(h, email.lower())
    assert (str(row["id"]), row["display_name"], row["role"]) == (uid, "An", "student")
    assert (row["status"], row["teacher_id"], row["age_confirmed_at"]) == ("active", a_id, h.now)
    assert re.fullmatch(r"scrypt\$32768\$8\$1\$[\w-]{22}\$[\w-]{43}", row["password_hash"])
    rows = h.owner_rows("select purpose, terms_version, granted from consents where user_id = %s", (uid,))
    assert sorted(tuple(r.values()) for r in rows) == [
        ("ai_processing", TERMS, ai),
        ("core_learning", TERMS, True),
    ]
    assert [(s, gone) for s, _, gone in membership(h, cid)] == [(uid, None)]
    assert h.owner_rows("select count(*) from audit_log") == records
    assert h.login(email, PASSWORD)
    assert register(h, made["code"]).status == 201  # a code is for many students


def test_the_first_failing_check_decides_the_error_on_registering(h: Harness, w: World) -> None:  # noqa: F811
    """Every request is wrong in all the ways listed after it, too."""
    taken = enrolled(h, w)[0]["email"]
    refused = {"core_learning": False, "ai_processing": True}
    minor = registration(email=taken, ageGroup="under_18", consents=refused)
    unwilling = registration(email=taken, consents=refused)
    bad = error(400, "invalid_input")
    for changes in (
        {"password": "short"},
        {"ageGroup": "17"},
        {"ageGroup": None},
        {"consents": None},
        {"consents": {"core_learning": True}},
        {"consents": {"core_learning": "true", "ai_processing": False}},
        {"displayName": " "},
        {"email": "nobody"},
    ):
        assert answer(register(h, "NOPE2222", minor | changes)) == bad
    assert answer(register(h, "NOPE2222", minor)) == error(403, "age_restricted")
    assert answer(register(h, "NOPE2222", unwilling)) == error(400, "consent_required")
    assert answer(register(h, "NOPE2222", registration(email=taken))) == NOT_FOUND
    assert answer(register(h, w.code, registration(email=taken))) == error(409, "email_taken")
    # Nobody is created by a refusal, with a good code either.
    for body, expected in ((minor, "age_restricted"), (unwilling, "consent_required")):
        body = body | {"email": f"refused{next(_n)}@test.local"}
        assert register(h, w.code, body).json == {"error": expected}
        assert users(h, body["email"]) == []


def test_two_registrations_with_one_email_make_one_account(h: Harness, w: World) -> None:  # noqa: F811
    cid = new_class(h, w.a)["id"]
    code = new_invite(h, w.a, cid)["code"]
    body = registration()
    insert = """insert into users (email, password_hash, display_name, role)
                values (%(e)s, 'x', 'First', 'teacher')"""
    res = while_locked(h, insert, "select 1", {"e": body["email"]}, lambda: register(h, code, body))
    assert answer(res) == error(409, "email_taken")
    assert [row["display_name"] for row in users(h, body["email"])] == ["First"]
    assert membership(h, cid) == []


def test_joining(h: Harness, w: World) -> None:  # noqa: F811
    cid, b_class = new_class(h, w.a)["id"], new_class(h, w.b)["id"]
    code, foreign, dead = (new_invite(h, *at)["code"] for at in ((w.a, cid), (w.b, b_class), (w.b, b_class)))
    h.owner_rows("update invites set disabled_at = now() where code = %s", (dead,))
    sid, _, cookie = student_of(h, w.code)
    assert answer(join(h, cookie, foreign)) == error(409, "other_teacher")
    assert answer(join(h, cookie, dead)) == NOT_FOUND
    assert membership(h, b_class) == []
    records = h.owner_rows("select count(*) from audit_log")
    assert answer(join(h, cookie, code)) == DONE
    joined = membership(h, cid)
    assert [(s, gone) for s, _, gone in joined] == [(sid, None)]
    with h.later(hours=1):  # already in: nothing changes
        assert answer(join(h, cookie, code)) == DONE
    assert membership(h, cid) == joined
    assert h.owner_rows("select count(*) from audit_log") == records


def test_two_joins_at_once_make_one_member(h: Harness, w: World) -> None:  # noqa: F811
    cid = new_class(h, w.a)["id"]
    code = new_invite(h, w.a, cid)["code"]
    sid, _, cookie = student_of(h, w.code)
    insert = """insert into class_members (class_id, teacher_id, student_id, joined_at)
                select id, teacher_id, %(s)s, '2026-11-01Z' from classes where id = %(c)s"""
    res = while_locked(h, insert, "select 1", {"s": sid, "c": cid}, lambda: join(h, cookie, code))
    assert answer(res) == DONE
    [(member, joined, removed)] = membership(h, cid)
    assert (member, joined.isoformat()[:10], removed) == (sid, "2026-11-01", None)


# ---- Transactions, and unexpected database errors ----


def test_transactions(h: Harness, w: World, ran: Callable[[], Trace]) -> None:  # noqa: F811
    """One connection for the session, then one with the caller's role. Visitors use the system's own,
    and none is open while a password is hashed."""
    cid = new_class(h, w.a)["id"]
    code = new_invite(h, w.a, cid)
    sid, _, cookie = student_of(h, code["code"])
    foreign = new_invite(h, w.b, new_class(h, w.b)["id"])["code"]
    ran()

    def traced(res: Result, status: int) -> Trace:
        assert res.status == status
        first, *rest = ran()
        assert first == ["session_identity"]
        return rest

    teacher, student = "npa_teacher", "npa_student"
    look, record, undone = "from classes", "insert into audit_log", "undone"
    assert traced(h.call(w.a, "GET", "/api/classes"), 200) == [[teacher, look]]
    assert traced(h.call(cookie, "GET", "/api/classes"), 200) == [[student, look]]
    full = [teacher, look, "from class_members", "from invites"]
    assert traced(h.call(w.a, "GET", f"/api/classes/{cid}"), 200) == [full]
    assert traced(h.call(cookie, "GET", f"/api/classes/{cid}"), 200) == [[student, look]]
    assert traced(h.call(w.a, "GET", f"/api/classes/{NO_ID}"), 404) == [[teacher, look, undone]]
    made = h.call(w.a, "POST", "/api/classes", {"name": "T"})
    assert traced(made, 201) == [[teacher, "insert into classes", record]]
    assert traced(rename(h, w.a, cid), 200) == [[teacher, look, "update classes", record]]
    assert traced(invite(h, w.a, cid), 201) == [[teacher, look, "insert into invites", record]]
    assert traced(disable(h, w.a, code["id"]), 204) == [[teacher, "from invites", "update invites", record]]
    assert traced(disable(h, w.a, code["id"]), 204) == [[teacher, "from invites"]]
    assert traced(disable(h, w.b, code["id"]), 404) == [[teacher, "from invites", undone]]
    assert traced(archive(h, w.a, cid), 204) == [[teacher, look, "update classes", record]]
    assert traced(archive(h, w.a, cid), 204) == [[teacher, look]]
    for refused in (rename, invite):
        assert traced(refused(h, w.a, cid), 409) == [[teacher, look, undone]]
    for missing in (rename, invite, archive):
        assert traced(missing(h, w.a, NO_ID), 404) == [[teacher, look, undone]]
    # Removing does not lock the class.
    assert traced(remove(h, w.a, cid, sid), 204) == [[teacher, "update class_members", record]]
    assert traced(remove(h, w.a, cid, sid), 404) == [[teacher, "update class_members", undone]]
    assert traced(join(h, cookie, w.code), 204) == [[student, "join_class"]]
    assert traced(join(h, cookie, foreign), 409) == [[student, "join_class", undone]]
    assert traced(join(h, cookie, "NOPE2222"), 404) == [[student, "join_class", undone]]

    for code_, status in ((w.code, 200), ("NOPE2222", 404)):
        assert preview(h, code_).status == status
        assert ran() == [["invite_preview"]]
    assert register(h, w.code).status == 201
    assert ran() == ["hash", ["register_student"]]
    assert register(h, "NOPE2222").status == 404
    assert ran() == ["hash", ["register_student", undone]]
    for refusal in ({"ageGroup": "under_18"}, {"consents": {"core_learning": False, "ai_processing": False}}):
        assert register(h, w.code, registration(**refusal)).status in (400, 403)
        assert ran() == []


def test_a_change_and_its_record_are_written_together(h: Harness, w: World, crashing: None) -> None:  # noqa: F811
    cid = new_class(h, w.a, "Whole")["id"]
    made = new_invite(h, w.a, cid)
    sid = student_of(h, made["code"])[0]
    before, classes = detail(h, w.a, cid), h.call(w.a, "GET", "/api/classes").json
    requests: list[Callable[[], Result]] = [
        lambda: h.call(w.a, "POST", "/api/classes", {"name": "Half"}),
        lambda: rename(h, w.a, cid),
        lambda: archive(h, w.a, cid),
        lambda: remove(h, w.a, cid, sid),
        lambda: invite(h, w.a, cid),
        lambda: disable(h, w.a, made["id"]),
    ]
    with without(h, "insert on audit_log", "npa_teacher"):
        for number, request in enumerate(requests):
            assert answer(request()) == error(500, "internal_error"), number
    assert detail(h, w.a, cid) == before
    assert h.call(w.a, "GET", "/api/classes").json == classes


def test_only_registering_and_joining_expect_errors_named_by_the_database(
    h: Harness,
    w: World,  # noqa: F811
    crashing: None,  # noqa: F811
) -> None:
    """A name the API knows is an answer there. Raised anywhere else, it is a fault."""
    cid = new_class(h, w.a)["id"]
    made = new_invite(h, w.a, cid)
    sid, _, cookie = student_of(h, w.code)
    member = student_of(h, made["code"])[0]
    h.owner_rows(
        "create function raise_name() returns trigger language plpgsql as "
        "$$ begin raise exception '%', tg_argv[0]; end $$"
    )
    fault, known = error(500, "internal_error"), error(409, "not_open")
    calls: list[tuple[str, str, Callable[[], Result], Any]] = [
        ("insert on users", "not_open", lambda: register(h, made["code"]), known),
        ("insert on users", "no_such_name", lambda: register(h, made["code"]), fault),
        ("insert on class_members", "not_open", lambda: join(h, cookie, made["code"]), known),
        ("insert on class_members", "no_such_name", lambda: join(h, cookie, made["code"]), fault),
        ("insert on classes", "not_found", lambda: h.call(w.a, "POST", "/api/classes", {"name": "N"}), fault),
        ("update on classes", "not_found", lambda: rename(h, w.a, cid), fault),
        ("update on classes", "not_found", lambda: archive(h, w.a, cid), fault),
        ("insert on invites", "not_found", lambda: invite(h, w.a, cid), fault),
        ("update on invites", "not_found", lambda: disable(h, w.a, made["id"]), fault),
        ("update on class_members", "not_found", lambda: remove(h, w.a, cid, member), fault),
    ]
    for event, name, request, expected in calls:
        table = event.split()[-1]
        h.owner_rows(
            f"create trigger fail before {event} for each row execute function raise_name('{name}')"
        )
        try:
            assert answer(request()) == expected, (event, name)
        finally:
            h.owner_rows(f"drop trigger fail on {table}")
    assert sid not in [m["id"] for m in detail(h, w.a, cid)["members"]]
