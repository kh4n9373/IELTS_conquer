"""Delegated student permissions (`class_members.permissions`) and `members.invite` enforcement (#381)."""

import shutil
from pathlib import Path

import psycopg
import pytest
from m3_helpers import make_class_with_students

from conftest import Harness, Result
from npa_api import testing
from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure import db as database
from npa_api.shared.infrastructure.db import with_identity
from npa_api.testing import create_test_db


def _set_perms(h: Harness, cookie: str, class_id: str, student_id: str, permissions: object) -> Result:
    return h.call(
        cookie,
        "PATCH",
        f"/api/classes/{class_id}/members/{student_id}/permissions",
        {"permissions": permissions},
    )


# AC 1: Default empty permissions for pre-migration and newly enrolled students.


def test_migration_0024_defaults_existing_members_to_empty_permissions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pre = tmp_path / "pre_0024"
    pre.mkdir()
    for path in sorted(database.MIGRATIONS_DIR.glob("*.sql")):
        if path.name < "0024_":
            shutil.copy2(path, pre / path.name)

    monkeypatch.setattr(database, "MIGRATIONS_DIR", pre)
    testing.destroy_test_template()
    tdb = create_test_db()
    try:
        owner_id = tdb.insert_user("mp1-owner@test.local", "teacher")
        student_id = tdb.insert_user("mp1-student@test.local", "student", owner_id)
        with tdb.owner_pool.connection() as conn:
            row = conn.execute(
                "insert into classes (teacher_id, name) values (%s, 'Pre-0024') returning id",
                (owner_id,),
            ).fetchone()
            assert row is not None
            class_id = row["id"]
            conn.execute(
                "insert into class_members (class_id, teacher_id, student_id) values (%s, %s, %s)",
                (class_id, owner_id, student_id),
            )

        monkeypatch.setattr(database, "MIGRATIONS_DIR", Path(database.__file__).parents[2] / "migrations")
        database.migrate(tdb.url)

        with tdb.owner_pool.connection() as conn:
            member = conn.execute(
                "select permissions from class_members where class_id = %s and student_id = %s",
                (class_id, student_id),
            ).fetchone()
        assert member == {"permissions": []}
    finally:
        tdb.destroy()
        testing.destroy_test_template()


def test_new_student_has_empty_permissions_by_default(h: Harness) -> None:
    h.create_user("mp1b-owner@test.local", "teacher")
    owner = h.login("mp1b-owner@test.local")
    class_id, [student] = make_class_with_students(h, owner, 1)

    detail = h.call(owner, "GET", f"/api/classes/{class_id}")
    assert detail.status == 200
    assert [m["permissions"] for m in detail.json["members"]] == [[]]
    assert detail.json["members"][0]["id"] == str(student.id)


# AC 2: owner, co_teacher, and admin can update a student's delegated permissions.


def test_owner_co_teacher_and_admin_can_update_student_permissions(h: Harness) -> None:
    h.create_user("mp2-admin@test.local", "admin")
    h.create_user("mp2-owner@test.local", "teacher")
    h.create_user("mp2-co@test.local", "teacher")

    admin = h.login("mp2-admin@test.local")
    owner = h.login("mp2-owner@test.local")
    co = h.login("mp2-co@test.local")

    class_id, [student] = make_class_with_students(h, owner, 1)
    assert (
        h.call(owner, "POST", f"/api/classes/{class_id}/teachers", {"email": "mp2-co@test.local"}).status
        == 201
    )

    # Owner sets multiple permissions (duplicates normalized).
    r1 = _set_perms(h, owner, class_id, str(student.id), ["members.invite", "files.manage", "files.manage"])
    assert r1.status == 200
    assert r1.json == {"studentId": str(student.id), "permissions": ["files.manage", "members.invite"]}

    # co_teacher updates to all 4 permissions.
    all_four = ["files.manage", "chat.moderate", "chat.announce", "members.invite"]
    r2 = _set_perms(h, co, class_id, str(student.id), list(reversed(all_four)))
    assert r2.status == 200
    assert r2.json == {"studentId": str(student.id), "permissions": all_four}

    # Member list reflects persisted permissions.
    members = h.call(owner, "GET", f"/api/classes/{class_id}").json["members"]
    assert members[0]["permissions"] == all_four

    # Admin clears permissions back to empty.
    r3 = _set_perms(h, admin, class_id, str(student.id), [])
    assert r3.status == 200
    assert r3.json == {"studentId": str(student.id), "permissions": []}

    # Audit log recorded the updates.
    actions = [
        r["action"]
        for r in h.owner_rows(
            "select action from audit_log where entity_id = %s order by created_at, id",
            (class_id,),
        )
    ]
    assert actions.count("class.update_member_permissions") == 3

    # Updating permissions for a non-member returns 404.
    non_member = h.create_user(
        "mp2-other-s@test.local",
        "student",
        h.owner_rows("select id from users where email = 'mp2-owner@test.local'")[0]["id"],
    )
    assert _set_perms(h, owner, class_id, str(non_member), ["files.manage"]).status == 404


# AC 3: Invalid permission codes are rejected (400/422) without mutating data.


def test_invalid_permission_codes_rejected_without_changing_data(h: Harness) -> None:
    h.create_user("mp3-owner@test.local", "teacher")
    owner = h.login("mp3-owner@test.local")
    class_id, [student] = make_class_with_students(h, owner, 1)

    assert _set_perms(h, owner, class_id, str(student.id), ["files.manage"]).status == 200

    for bad in (
        ["invalid.perm"],
        ["files.manage", "admin.all"],
        [""],
        [123],
        None,
        "files.manage",
    ):
        res = _set_perms(h, owner, class_id, str(student.id), bad)
        assert res.status in (400, 422), (bad, res.status, res.text)

    # Data remains unchanged.
    members = h.call(owner, "GET", f"/api/classes/{class_id}").json["members"]
    assert members[0]["permissions"] == ["files.manage"]

    # DB CHECK constraint also rejects invalid values directly.
    with (
        pytest.raises(psycopg.errors.CheckViolation),
        h.db.owner_pool.connection() as conn,
    ):
        conn.execute(
            "update class_members set permissions = array['bogus.perm'] "
            "where class_id = %s and student_id = %s",
            (class_id, student.id),
        )


# AC 4: Students (even with delegated permissions) and outsider teachers cannot update permissions.


def test_student_and_stranger_teacher_cannot_update_permissions(h: Harness) -> None:
    h.create_user("mp4-owner@test.local", "teacher")
    stranger_id = h.create_user("mp4-stranger@test.local", "teacher")
    owner = h.login("mp4-owner@test.local")
    stranger = h.login("mp4-stranger@test.local")

    class_id, [s1, s2] = make_class_with_students(h, owner, 2)
    assert _set_perms(h, owner, class_id, str(s1.id), ["files.manage", "members.invite"]).status == 200

    # Student without permissions and student WITH permissions both get 403.
    assert _set_perms(h, s2.cookie, class_id, str(s2.id), ["members.invite"]).status == 403
    assert _set_perms(h, s1.cookie, class_id, str(s2.id), ["files.manage"]).status == 403
    assert _set_perms(h, s1.cookie, class_id, str(s1.id), ["chat.moderate"]).status == 403

    # Stranger teacher gets 404.
    assert _set_perms(h, stranger, class_id, str(s2.id), ["files.manage"]).status == 404

    # Direct SQL RLS check: student has no UPDATE privilege on class_members.
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        with_identity(
            h.db.app_pool,
            Identity(
                s1.id,
                "student",
                h.owner_rows("select teacher_id from classes where id = %s", (class_id,))[0]["teacher_id"],
            ),
        ) as tx,
    ):
        tx.execute(
            "update class_members set permissions = array['chat.moderate'] "
            "where class_id = %s and student_id = %s",
            (class_id, s1.id),
        )

    # Stranger teacher updates 0 rows under RLS.
    with with_identity(h.db.app_pool, Identity(stranger_id, "teacher", stranger_id)) as tx:
        res = tx.execute(
            "update class_members set permissions = array['chat.moderate'] "
            "where class_id = %s and student_id = %s",
            (class_id, s2.id),
        )
        assert res.rowcount == 0


# AC 5: Student with `members.invite` can list & create invites until revoked (or removed / owner locked).


def test_student_with_members_invite_can_list_and_create_invites_until_revoked(h: Harness) -> None:
    owner_id = h.create_user("mp5-owner@test.local", "teacher")
    h.create_user("mp5-co@test.local", "teacher")
    owner = h.login("mp5-owner@test.local")
    co = h.login("mp5-co@test.local")

    class_id, [s1, s2] = make_class_with_students(h, owner, 2)
    other_class_id, [outsider] = make_class_with_students(h, owner, 1)
    assert (
        h.call(owner, "POST", f"/api/classes/{class_id}/teachers", {"email": "mp5-co@test.local"}).status
        == 201
    )

    other_inv = h.call(owner, "POST", f"/api/classes/{other_class_id}/invites", {"expiresInDays": 7}).json

    # Enrolled student without permission gets 403; unenrolled student gets 404.
    assert h.call(s1.cookie, "GET", f"/api/classes/{class_id}/invites").status == 403
    assert h.call(s1.cookie, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": 7}).status == 403
    assert h.call(outsider.cookie, "GET", f"/api/classes/{class_id}/invites").status == 404
    assert (
        h.call(outsider.cookie, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": 7}).status
        == 404
    )

    # Teachers (owner & co_teacher) can list invites via GET /api/classes/{id}/invites.
    assert h.call(owner, "GET", f"/api/classes/{class_id}/invites").status == 200
    assert h.call(co, "GET", f"/api/classes/{class_id}/invites").status == 200

    # Grant `members.invite` to s1.
    assert _set_perms(h, owner, class_id, str(s1.id), ["members.invite"]).status == 200

    # s1 can create an invite and list usable invites for this class only (never other_class_id's invite).
    created = h.call(s1.cookie, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": 7})
    assert created.status == 201
    listed = h.call(s1.cookie, "GET", f"/api/classes/{class_id}/invites")
    assert listed.status == 200
    listed_ids = [i["id"] for i in listed.json]
    assert created.json["id"] in listed_ids
    assert other_inv["id"] not in listed_ids

    # Student still cannot disable invites.
    assert h.call(s1.cookie, "POST", f"/api/invites/{created.json['id']}/disable").status == 403

    # The student-created invite actually works for previewing the class.
    assert h.call(None, "GET", f"/api/invites/{created.json['code']}").status == 200

    # s2 still has no permission -> 403.
    assert h.call(s2.cookie, "GET", f"/api/classes/{class_id}/invites").status == 403
    assert h.call(s2.cookie, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": 7}).status == 403

    # Teacher revokes `members.invite` -> immediate 403.
    assert _set_perms(h, co, class_id, str(s1.id), []).status == 200
    assert h.call(s1.cookie, "GET", f"/api/classes/{class_id}/invites").status == 403
    assert h.call(s1.cookie, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": 7}).status == 403

    # Re-grant, then lock owner teacher -> student cannot list or create invites while teacher is locked.
    assert _set_perms(h, owner, class_id, str(s1.id), ["members.invite"]).status == 200
    h.owner_rows("update users set status = 'locked' where id = %s", (owner_id,))
    try:
        assert h.call(s1.cookie, "GET", f"/api/classes/{class_id}/invites").status == 403
        assert (
            h.call(s1.cookie, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": 7}).status == 403
        )
    finally:
        h.owner_rows("update users set status = 'active' where id = %s", (owner_id,))

    # Removing s1 revokes access immediately and resets permissions upon rejoin.
    assert h.call(owner, "DELETE", f"/api/classes/{class_id}/members/{s1.id}").status == 204
    assert h.call(s1.cookie, "GET", f"/api/classes/{class_id}/invites").status == 404
    assert h.call(s1.cookie, "POST", f"/api/invites/{created.json['code']}/join").status == 204
    assert h.call(s1.cookie, "GET", f"/api/classes/{class_id}").json["myPermissions"] == []
    assert h.call(s1.cookie, "GET", f"/api/classes/{class_id}/invites").status == 403


# AC 6: Archived class rejects permission updates and invite creation/viewing by student.


def test_archived_class_rejects_permission_updates_and_invite_creation(h: Harness) -> None:
    h.create_user("mp6-admin@test.local", "admin")
    h.create_user("mp6-owner@test.local", "teacher")
    h.create_user("mp6-co@test.local", "teacher")

    admin = h.login("mp6-admin@test.local")
    owner = h.login("mp6-owner@test.local")
    co = h.login("mp6-co@test.local")

    class_id, [student] = make_class_with_students(h, owner, 1)
    assert (
        h.call(owner, "POST", f"/api/classes/{class_id}/teachers", {"email": "mp6-co@test.local"}).status
        == 201
    )
    assert _set_perms(h, owner, class_id, str(student.id), ["members.invite"]).status == 200

    assert h.call(owner, "POST", f"/api/classes/{class_id}/archive").status == 204

    for cookie in (owner, co, admin):
        res = _set_perms(h, cookie, class_id, str(student.id), ["files.manage"])
        assert res.status == 409
        assert res.json == {"error": "class_archived"}

    for cookie in (owner, co, student.cookie):
        res = h.call(cookie, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": 7})
        assert res.status == 409
        assert res.json == {"error": "class_archived"}

    res_list = h.call(student.cookie, "GET", f"/api/classes/{class_id}/invites")
    assert res_list.status == 409
    assert res_list.json == {"error": "class_archived"}


# AC 7: Student class detail and list include `myPermissions`.


def test_student_class_detail_and_list_include_my_permissions(h: Harness) -> None:
    h.create_user("mp7-owner@test.local", "teacher")
    owner = h.login("mp7-owner@test.local")

    class_a, [student] = make_class_with_students(h, owner, 1)
    class_b = h.call(owner, "POST", "/api/classes", {"name": "Class B"}).json["id"]
    inv_b = h.call(owner, "POST", f"/api/classes/{class_b}/invites", {"expiresInDays": 7}).json["code"]
    assert h.call(student.cookie, "POST", f"/api/invites/{inv_b}/join").status == 204

    assert h.call(student.cookie, "GET", f"/api/classes/{class_a}").json["myPermissions"] == []
    assert h.call(student.cookie, "GET", f"/api/classes/{class_b}").json["myPermissions"] == []

    assert _set_perms(h, owner, class_a, str(student.id), ["files.manage", "chat.announce"]).status == 200

    detail_a = h.call(student.cookie, "GET", f"/api/classes/{class_a}").json
    detail_b = h.call(student.cookie, "GET", f"/api/classes/{class_b}").json
    assert detail_a["myPermissions"] == ["files.manage", "chat.announce"]
    assert detail_b["myPermissions"] == []

    by_id = {c["id"]: c["myPermissions"] for c in h.call(student.cookie, "GET", "/api/classes").json}
    assert by_id[class_a] == ["files.manage", "chat.announce"]
    assert by_id[class_b] == []


# RLS & SECURITY DEFINER hardening checks.


def test_rls_and_has_class_permission_deny_by_default_and_prevent_spoofing(h: Harness) -> None:
    owner_id = h.create_user("mp8-owner@test.local", "teacher")
    other_teacher_id = h.create_user("mp8-other@test.local", "teacher")
    owner = h.login("mp8-owner@test.local")

    class_a, [student] = make_class_with_students(h, owner, 1)
    class_b = h.call(owner, "POST", "/api/classes", {"name": "Class B"}).json["id"]
    inv_b = h.call(owner, "POST", f"/api/classes/{class_b}/invites", {"expiresInDays": 7}).json["id"]
    assert _set_perms(h, owner, class_a, str(student.id), ["members.invite"]).status == 200

    # Unset app.user_id returns False for app.has_class_permission and 0 rows on class_members / invites.
    for role in ("npa_teacher", "npa_student", "npa_admin"):
        with h.db.app_pool.connection() as conn:
            conn.execute(f"set local role {role}".encode())
            row = conn.execute(
                "select app.has_class_permission(%s, 'members.invite') as ok", (class_a,)
            ).fetchone()
            assert row is not None and row["ok"] is False, role
            assert conn.execute("select 1 from class_members").fetchall() == [], role
            if role != "npa_admin":
                assert conn.execute("select 1 from invites").fetchall() == [], role
            conn.rollback()

    student_ident = Identity(student.id, "student", owner_id)

    # Student with `members.invite` in class_a cannot see or insert invites for class_b.
    with with_identity(h.db.app_pool, student_ident) as tx:
        rows = tx.execute("select id from invites where id = %s", (inv_b,)).fetchall()
        assert rows == []
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        with_identity(h.db.app_pool, student_ident) as tx,
    ):
        tx.execute(
            "insert into invites (class_id, teacher_id, code, expires_at)"
            " values (%s, %s, 'SPOOF111', now() + interval '7 days')",
            (class_b, owner_id),
        )

    # Student cannot spoof invites.teacher_id to another teacher even in class_a.
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        with_identity(h.db.app_pool, student_ident) as tx,
    ):
        tx.execute(
            "insert into invites (class_id, teacher_id, code, expires_at)"
            " values (%s, %s, 'SPOOF222', now() + interval '7 days')",
            (class_a, other_teacher_id),
        )

    # Once class_a is archived, RLS blocks direct SQL SELECT/INSERT on invites for student.
    assert h.call(owner, "POST", f"/api/classes/{class_a}/archive").status == 204
    with with_identity(h.db.app_pool, student_ident) as tx:
        assert tx.execute("select 1 from invites where class_id = %s", (class_a,)).fetchall() == []
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        with_identity(h.db.app_pool, student_ident) as tx,
    ):
        tx.execute(
            "insert into invites (class_id, teacher_id, code, expires_at)"
            " values (%s, %s, 'ARCH1111', now() + interval '7 days')",
            (class_a, owner_id),
        )
