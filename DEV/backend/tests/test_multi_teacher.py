"""Multi-teacher classes (`class_teachers`) and cross-module RLS (#380)."""

import shutil
from pathlib import Path
from typing import Any

import psycopg
import pytest
from m3_helpers import make_class_with_students, publish_test
from test_attempts import enter, item, save, submit_with

from conftest import Harness, Result
from npa_api import testing
from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure import db as database
from npa_api.shared.infrastructure.db import with_identity
from npa_api.testing import create_test_db


def _add_teacher(h: Harness, cookie: str, class_id: str, email: str) -> Result:
    return h.call(cookie, "POST", f"/api/classes/{class_id}/teachers", {"email": email})


def _assign(h: Harness, cookie: str, test_id: str, class_id: str, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "testId": test_id,
        "classId": class_id,
        "opensAt": "2026-11-22T04:00:00Z",
        "dueAt": "2026-11-23T04:00:00Z",
        "maxAttempts": 1,
        "mode": "exam",
        **extra,
    }
    res = h.call(cookie, "POST", "/api/assignments", body)
    assert res.status == 201, res.text
    out: dict[str, Any] = res.json
    return out


def _hand_in(h: Harness, student: Any, assignment_id: str, answers: dict[int, str]) -> str:
    with h.later(hours=2):
        attempt_id, token = enter(h, student, assignment_id)
        items = [item(n, v, n) for n, v in answers.items()]
        assert save(h, student, attempt_id, token, *items).status == 200
        assert submit_with(h, student, attempt_id, token).status == 200
    return attempt_id


# AC 1: Existing classes are backfilled into class_teachers as owner without data loss.


def test_migration_0023_backfills_existing_classes_as_owner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pre = tmp_path / "pre_0023"
    pre.mkdir()
    for path in sorted(database.MIGRATIONS_DIR.glob("*.sql")):
        if path.name < "0023_":
            shutil.copy2(path, pre / path.name)

    monkeypatch.setattr(database, "MIGRATIONS_DIR", pre)
    testing.destroy_test_template()
    tdb = create_test_db()
    try:
        owner_id = tdb.insert_user("backfill-owner@test.local", "teacher")
        with tdb.owner_pool.connection() as conn:
            row = conn.execute(
                "insert into classes (teacher_id, name) values (%s, 'Pre-migration class') returning id",
                (owner_id,),
            ).fetchone()
            assert row is not None
            class_id = row["id"]

        monkeypatch.setattr(database, "MIGRATIONS_DIR", Path(database.__file__).parents[2] / "migrations")
        database.migrate(tdb.url)

        with tdb.owner_pool.connection() as conn:
            rows = conn.execute(
                "select class_id, teacher_id, role from class_teachers where class_id = %s",
                (class_id,),
            ).fetchall()
            cls = conn.execute("select name, status from classes where id = %s", (class_id,)).fetchone()
        assert rows == [{"class_id": class_id, "teacher_id": owner_id, "role": "owner"}]
        assert cls == {"name": "Pre-migration class", "status": "active"}
    finally:
        tdb.destroy()
        testing.destroy_test_template()


# AC 2: Owner or admin adds active teacher as co_teacher; invalid targets return 404/400.


def test_owner_and_admin_can_add_co_teacher_and_validate_target(h: Harness) -> None:
    h.create_user("mt2-admin@test.local", "admin")
    owner_id = h.create_user("mt2-owner@test.local", "teacher")
    co1_id = h.create_user("mt2-co1@test.local", "teacher")
    co2_id = h.create_user("mt2-co2@test.local", "teacher")
    locked_id = h.create_user("mt2-locked@test.local", "teacher")
    h.owner_rows("update users set status = 'locked' where id = %s", (locked_id,))

    admin = h.login("mt2-admin@test.local")
    owner = h.login("mt2-owner@test.local")
    co1 = h.login("mt2-co1@test.local")

    class_id, students = make_class_with_students(h, owner, 1)

    # Validation failures: unknown (404), non-teacher (400), locked (400), already in class (400).
    assert _add_teacher(h, owner, class_id, "nobody@test.local").status == 404
    assert _add_teacher(h, owner, class_id, students[0].email).status == 400
    assert _add_teacher(h, owner, class_id, "mt2-locked@test.local").status == 400
    assert _add_teacher(h, owner, class_id, "mt2-owner@test.local").status == 400

    # Owner adds co1.
    added = _add_teacher(h, owner, class_id, "MT2-CO1@test.local")
    assert added.status == 201
    assert added.json["id"] == str(co1_id)
    assert added.json["email"] == "mt2-co1@test.local"
    assert added.json["role"] == "co_teacher"

    # Duplicate co-teacher returns 400.
    assert _add_teacher(h, owner, class_id, "mt2-co1@test.local").status == 400

    # Admin adds co2.
    added2 = _add_teacher(h, admin, class_id, "mt2-co2@test.local")
    assert added2.status == 201
    assert added2.json["id"] == str(co2_id)
    assert added2.json["role"] == "co_teacher"

    # Listing teachers shows owner first, then co_teachers.
    listed = h.call(co1, "GET", f"/api/classes/{class_id}/teachers")
    assert listed.status == 200
    assert [(t["id"], t["role"]) for t in listed.json] == [
        (str(owner_id), "owner"),
        (str(co1_id), "co_teacher"),
        (str(co2_id), "co_teacher"),
    ]

    # GET /api/classes returns myRole for both owner and co_teacher.
    owner_classes = {c["id"]: c["myRole"] for c in h.call(owner, "GET", "/api/classes").json}
    co1_classes = {c["id"]: c["myRole"] for c in h.call(co1, "GET", "/api/classes").json}
    assert owner_classes[class_id] == "owner"
    assert co1_classes[class_id] == "co_teacher"


# AC 3: co_teacher gets 403 on add/remove teacher and archive class.


def test_co_teacher_forbidden_from_managing_teachers_and_archiving(h: Harness) -> None:
    h.create_user("mt3-admin@test.local", "admin")
    h.create_user("mt3-owner@test.local", "teacher")
    co1_id = h.create_user("mt3-co1@test.local", "teacher")
    h.create_user("mt3-co2@test.local", "teacher")

    admin = h.login("mt3-admin@test.local")
    owner = h.login("mt3-owner@test.local")
    co1 = h.login("mt3-co1@test.local")

    class_id = h.call(owner, "POST", "/api/classes", {"name": "Shared"}).json["id"]
    assert _add_teacher(h, owner, class_id, "mt3-co1@test.local").status == 201

    assert _add_teacher(h, co1, class_id, "mt3-co2@test.local").status == 403
    assert h.call(co1, "DELETE", f"/api/classes/{class_id}/teachers/{co1_id}").status == 403
    assert h.call(co1, "POST", f"/api/classes/{class_id}/archive").status == 403

    # Admin can archive the class.
    assert h.call(admin, "POST", f"/api/classes/{class_id}/archive").status == 204


# AC 4: Removing co_teacher revokes access immediately; owner cannot remove self.


def test_removing_co_teacher_revokes_access_and_owner_cannot_remove_self(h: Harness) -> None:
    owner_id = h.create_user("mt4-owner@test.local", "teacher")
    co_id = h.create_user("mt4-co@test.local", "teacher")
    owner = h.login("mt4-owner@test.local")
    co = h.login("mt4-co@test.local")

    class_id, [student] = make_class_with_students(h, owner, 1)
    assert _add_teacher(h, owner, class_id, "mt4-co@test.local").status == 201

    # Owner cannot remove self from owner role.
    assert h.call(owner, "DELETE", f"/api/classes/{class_id}/teachers/{owner_id}").status in (400, 403)

    owner_test = publish_test(h, owner, answers={1: ["alpha"], 2: ["beta"], 3: ["gamma"]})
    asg = _assign(h, owner, owner_test, class_id)
    attempt_id = _hand_in(h, student, asg["id"], {1: "alpha", 2: "wrong"})

    # Before removal, co_teacher can access class, assignment, attempt, and stats.
    assert h.call(co, "GET", f"/api/classes/{class_id}").status == 200
    assert h.call(co, "GET", f"/api/assignments/{asg['id']}").status == 200
    assert h.call(co, "GET", f"/api/attempts/{attempt_id}/result").status == 200
    assert h.call(co, "GET", f"/api/assignments/{asg['id']}/stats").status == 200

    # Owner removes co_teacher.
    assert h.call(owner, "DELETE", f"/api/classes/{class_id}/teachers/{co_id}").status == 204

    # Immediately rejected on every class/assignment/attempt/stats endpoint.
    assert h.call(co, "GET", f"/api/classes/{class_id}").status in (403, 404)
    assert class_id not in [c["id"] for c in h.call(co, "GET", "/api/classes").json]
    assert h.call(co, "GET", f"/api/assignments/{asg['id']}").status in (403, 404)
    assert h.call(co, "GET", f"/api/attempts/{attempt_id}/result").status in (403, 404)
    assert h.call(co, "GET", f"/api/attempts/{attempt_id}/review").status in (403, 404)
    assert h.call(co, "GET", f"/api/assignments/{asg['id']}/stats").status in (403, 404)


# AC 5: co_teacher assigns their own published Test to shared class; student can sit & submit it.


def test_co_teacher_assigns_own_test_to_shared_class_and_student_submits(h: Harness) -> None:
    h.create_user("mt5-owner@test.local", "teacher")
    h.create_user("mt5-co@test.local", "teacher")
    owner = h.login("mt5-owner@test.local")
    co = h.login("mt5-co@test.local")

    class_id, [student] = make_class_with_students(h, owner, 1)
    assert _add_teacher(h, owner, class_id, "mt5-co@test.local").status == 201

    co_test = publish_test(h, co, answers={1: ["one"], 2: ["two"], 3: ["three"]})
    asg = _assign(h, co, co_test, class_id)
    assert asg["classId"] == class_id
    assert asg["recipientCount"] == 1

    # Student sees the assignment, starts it, saves answers, and submits.
    mine = h.call(student.cookie, "GET", "/api/my/assignments")
    assert mine.status == 200
    assert any(a["id"] == asg["id"] for a in mine.json)

    attempt_id = _hand_in(h, student, asg["id"], {1: "one", 2: "two", 3: "nope"})

    # Both co_teacher and owner see the graded result.
    for cookie in (co, owner):
        res = h.call(cookie, "GET", f"/api/attempts/{attempt_id}/result")
        assert res.status == 200
        assert res.json["correct"] == 2


# AC 6: co_teacher views members, attempts, stats, and writes comments & causes on owner's assignment.


def test_co_teacher_reviews_stats_comments_and_causes_on_owner_assignment(h: Harness) -> None:
    h.create_user("mt6-owner@test.local", "teacher")
    h.create_user("mt6-co@test.local", "teacher")
    owner = h.login("mt6-owner@test.local")
    co = h.login("mt6-co@test.local")

    class_id, [student] = make_class_with_students(h, owner, 1)
    assert _add_teacher(h, owner, class_id, "mt6-co@test.local").status == 201

    owner_test = publish_test(h, owner, answers={1: ["alpha"], 2: ["beta"], 3: ["gamma"]})
    asg = _assign(h, owner, owner_test, class_id)
    attempt_id = _hand_in(h, student, asg["id"], {1: "alpha", 2: "wrong", 3: "gamma"})

    # Co-teacher sees class members (users_teacher_students RLS).
    cls_detail = h.call(co, "GET", f"/api/classes/{class_id}")
    assert cls_detail.status == 200
    assert [m["id"] for m in cls_detail.json["members"]] == [str(student.id)]

    # Co-teacher sees owner's assignment in GET /api/assignments and detail.
    assert any(a["id"] == asg["id"] for a in h.call(co, "GET", "/api/assignments").json)
    asg_detail = h.call(co, "GET", f"/api/assignments/{asg['id']}")
    assert asg_detail.status == 200
    assert asg_detail.json["testTitle"]

    # Co-teacher reads result, review, and stats.
    with h.later(hours=4):
        assert h.call(co, "GET", f"/api/attempts/{attempt_id}/result").status == 200
        review = h.call(co, "GET", f"/api/attempts/{attempt_id}/review")
        assert review.status == 200
        assert review.json["student"]["name"]

        stats = h.call(co, "GET", f"/api/assignments/{asg['id']}/stats")
        assert stats.status == 200
        assert stats.json["graded"] == 1

        # Co-teacher creates & updates comment and error cause.
        c1 = h.call(co, "PUT", f"/api/attempts/{attempt_id}/comments/2", {"text": "Check paragraph 2"})
        assert c1.status == 200
        c2 = h.call(co, "PUT", f"/api/attempts/{attempt_id}/comments/2", {"text": "Updated note"})
        assert c2.status == 200

        e1 = h.call(co, "PUT", f"/api/attempts/{attempt_id}/causes/2", {"cause": "paraphrase"})
        assert e1.status == 200
        e2 = h.call(co, "PUT", f"/api/attempts/{attempt_id}/causes/2", {"cause": "trap"})
        assert e2.status == 200

        # Owner sees the comment and cause written by co_teacher.
        owner_review = h.call(owner, "GET", f"/api/attempts/{attempt_id}/review")
        assert owner_review.status == 200
        q2 = next(i for i in owner_review.json["items"] if i["number"] == 2)
        assert q2["comment"]["text"] == "Updated note"
        assert q2["cause"] == "trap"


# AC 7: co_teacher cannot list, view, edit owner's tests or answer keys (authoring RLS isolation).


def test_co_teacher_cannot_access_owner_authoring_tests_or_keys(h: Harness) -> None:
    h.create_user("mt7-owner@test.local", "teacher")
    h.create_user("mt7-co@test.local", "teacher")
    owner = h.login("mt7-owner@test.local")
    co = h.login("mt7-co@test.local")

    class_id, _ = make_class_with_students(h, owner, 1)
    assert _add_teacher(h, owner, class_id, "mt7-co@test.local").status == 201

    owner_test = publish_test(h, owner, answers={1: ["alpha"], 2: ["beta"], 3: ["gamma"]})
    co_test = publish_test(h, co, answers={1: ["x"], 2: ["y"], 3: ["z"]})

    # Co-teacher only sees their own test in GET /api/tests.
    co_tests = [t["id"] for t in h.call(co, "GET", "/api/tests").json]
    assert co_test in co_tests
    assert owner_test not in co_tests

    # Co-teacher gets 404 on owner's test detail, edit, and answer key.
    assert h.call(co, "GET", f"/api/tests/{owner_test}").status == 404
    assert h.call(co, "PATCH", f"/api/tests/{owner_test}", {"title": "Stolen"}).status == 404
    assert h.call(co, "GET", f"/api/tests/{owner_test}/key").status == 404


# AC 8: Stranger teacher blocked by RLS; unset app.user_id sees 0 rows on class_teachers.


def test_stranger_teacher_and_unset_user_id_blocked_by_rls(h: Harness) -> None:
    h.create_user("mt8-owner@test.local", "teacher")
    h.create_user("mt8-co@test.local", "teacher")
    stranger_id = h.create_user("mt8-stranger@test.local", "teacher")
    owner = h.login("mt8-owner@test.local")
    stranger = h.login("mt8-stranger@test.local")

    class_id, [student] = make_class_with_students(h, owner, 1)
    assert _add_teacher(h, owner, class_id, "mt8-co@test.local").status == 201
    owner_test = publish_test(h, owner, answers={1: ["alpha"], 2: ["beta"], 3: ["gamma"]})
    asg = _assign(h, owner, owner_test, class_id)
    attempt_id = _hand_in(h, student, asg["id"], {1: "alpha", 2: "wrong"})

    # Stranger teacher is blocked at API level.
    assert h.call(stranger, "GET", f"/api/classes/{class_id}").status == 404
    assert h.call(stranger, "GET", f"/api/classes/{class_id}/teachers").status == 404
    assert h.call(stranger, "GET", f"/api/assignments/{asg['id']}").status == 404
    assert h.call(stranger, "GET", f"/api/attempts/{attempt_id}/result").status == 404
    assert h.call(stranger, "GET", f"/api/assignments/{asg['id']}/stats").status == 404
    assert h.call(stranger, "PUT", f"/api/attempts/{attempt_id}/comments/2", {"text": "nope"}).status == 404
    assert h.call(stranger, "PUT", f"/api/attempts/{attempt_id}/causes/2", {"cause": "trap"}).status == 404

    # Stranger teacher sees 0 rows directly under npa_teacher RLS.
    stranger_ident = Identity(stranger_id, "teacher", stranger_id)
    with with_identity(h.db.app_pool, stranger_ident) as tx:
        for table in (
            "class_teachers",
            "classes",
            "class_members",
            "assignments",
            "attempts",
            "attempt_comments",
            "attempt_error_causes",
        ):
            assert tx.execute(f"select 1 from {table}".encode()).fetchall() == [], table

    # Unset app.user_id returns 0 rows on class_teachers for every role (no RLS leak).
    for role in ("npa_teacher", "npa_student", "npa_admin"):
        with h.db.app_pool.connection() as conn:
            conn.execute(f"set local role {role}".encode())
            assert conn.execute("select 1 from class_teachers").fetchall() == [], role
            conn.rollback()

    # Plain npa_app without SET LOCAL ROLE has no direct grant on class_teachers.
    with pytest.raises(psycopg.errors.InsufficientPrivilege), h.db.app_pool.connection() as conn:
        conn.execute("select 1 from class_teachers")


# AC 9: Owner and co_teacher key correction (Sửa đáp án / Chấm lại) regrades attempts in shared class.


def test_key_correction_regrades_shared_class_attempts_for_owner_and_co_teacher(h: Harness) -> None:
    h.create_user("mt9-owner@test.local", "teacher")
    h.create_user("mt9-co@test.local", "teacher")
    owner = h.login("mt9-owner@test.local")
    co = h.login("mt9-co@test.local")

    class_id, [student] = make_class_with_students(h, owner, 1)
    assert _add_teacher(h, owner, class_id, "mt9-co@test.local").status == 201

    # Owner's test assigned to shared class, then key corrected.
    owner_test = publish_test(h, owner, answers={1: ["alpha"], 2: ["beta"], 3: ["gamma"]})
    owner_asg = _assign(h, owner, owner_test, class_id)
    owner_attempt = _hand_in(h, student, owner_asg["id"], {1: "alpha", 2: "alt-beta", 3: "gamma"})

    corr_owner = h.call(
        owner,
        "POST",
        f"/api/tests/{owner_test}/key/corrections",
        {
            "baseVersion": 1,
            "items": [
                {"number": 1, "answers": ["alpha"]},
                {"number": 2, "answers": ["beta", "alt-beta"]},
                {"number": 3, "answers": ["gamma"]},
            ],
        },
    )
    assert corr_owner.status == 200
    assert corr_owner.json == {"version": 2, "regraded": 1, "scoreChanged": 1}
    assert h.call(co, "GET", f"/api/attempts/{owner_attempt}/result").json["correct"] == 3

    # Co-teacher's test assigned to shared class, then key corrected by co_teacher.
    co_test = publish_test(h, co, answers={1: ["one"], 2: ["two"], 3: ["three"]})
    co_asg = _assign(h, co, co_test, class_id)
    co_attempt = _hand_in(h, student, co_asg["id"], {1: "one", 2: "alt-two", 3: "three"})

    corr_co = h.call(
        co,
        "POST",
        f"/api/tests/{co_test}/key/corrections",
        {
            "baseVersion": 1,
            "items": [
                {"number": 1, "answers": ["one"]},
                {"number": 2, "answers": ["two", "alt-two"]},
                {"number": 3, "answers": ["three"]},
            ],
        },
    )
    assert corr_co.status == 200
    assert corr_co.json == {"version": 2, "regraded": 1, "scoreChanged": 1}
    assert h.call(owner, "GET", f"/api/attempts/{co_attempt}/result").json["correct"] == 3
    assert h.call(co, "GET", f"/api/tests/{co_test}/key/history").status == 200


# Round-1 review hardening tests: RLS invariants, lookup_teacher_by_email, viewer roles & co-teacher ops.


def test_rls_blocks_member_spoofing_class_hijack_unarchive_and_invite_spoofing(h: Harness) -> None:
    admin_id = h.create_user("mt10-admin@test.local", "admin")
    owner_id = h.create_user("mt10-owner@test.local", "teacher")
    co_id = h.create_user("mt10-co@test.local", "teacher")
    other_id = h.create_user("mt10-other@test.local", "teacher")
    other_student_id = h.create_user("mt10-other-s@test.local", "student", other_id)

    owner = h.login("mt10-owner@test.local")
    class_id, [student] = make_class_with_students(h, owner, 1)
    assert _add_teacher(h, owner, class_id, "mt10-co@test.local").status == 201

    owner_ident = Identity(owner_id, "teacher", owner_id)
    co_ident = Identity(co_id, "teacher", co_id)

    # Neither owner nor co_teacher can insert another teacher's student or an admin into class_members.
    for ident in (owner_ident, co_ident):
        for bad_uid in (other_student_id, admin_id):
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                with_identity(h.db.app_pool, ident) as tx,
            ):
                tx.execute(
                    "insert into class_members (class_id, teacher_id, student_id) values (%s, %s, %s)",
                    (class_id, owner_id, bad_uid),
                )

    # co_teacher cannot spoof class_members.teacher_id or invites.teacher_id as themselves.
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        with_identity(h.db.app_pool, co_ident) as tx,
    ):
        tx.execute(
            "update class_members set teacher_id = %s where class_id = %s and student_id = %s",
            (co_id, class_id, student.id),
        )
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        with_identity(h.db.app_pool, co_ident) as tx,
    ):
        tx.execute(
            "insert into invites (class_id, teacher_id, code, expires_at)"
            " values (%s, %s, 'BADCO999', now() + interval '7 days')",
            (class_id, co_id),
        )

    # co_teacher cannot hijack classes.teacher_id or archive the class directly via SQL.
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        with_identity(h.db.app_pool, co_ident) as tx,
    ):
        tx.execute("update classes set teacher_id = %s where id = %s", (co_id, class_id))
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        with_identity(h.db.app_pool, co_ident) as tx,
    ):
        tx.execute("update classes set status = 'archived' where id = %s", (class_id,))

    # Once owner archives the class, co_teacher cannot unarchive it via direct SQL (0 rows visible to UPDATE).
    assert h.call(owner, "POST", f"/api/classes/{class_id}/archive").status == 204
    with with_identity(h.db.app_pool, co_ident) as tx:
        res = tx.execute("update classes set status = 'active' where id = %s", (class_id,))
        assert res.rowcount == 0


def test_lookup_teacher_by_email_requires_authenticated_owner_or_admin(h: Harness) -> None:
    admin_id = h.create_user("mt11-admin@test.local", "admin")
    owner_id = h.create_user("mt11-owner@test.local", "teacher")
    co_id = h.create_user("mt11-co@test.local", "teacher")
    stranger_id = h.create_user("mt11-stranger@test.local", "teacher")
    h.create_user("mt11-target@test.local", "teacher")

    owner = h.login("mt11-owner@test.local")
    class_id = h.call(owner, "POST", "/api/classes", {"name": "Lookup"}).json["id"]
    assert _add_teacher(h, owner, class_id, "mt11-co@test.local").status == 201

    # Unset app.user_id returns 0 rows even under npa_teacher or npa_admin.
    for role in ("npa_teacher", "npa_admin"):
        with h.db.app_pool.connection() as conn:
            conn.execute(f"set local role {role}".encode())
            rows = conn.execute(
                "select * from app.lookup_teacher_by_email(%s, %s)",
                (class_id, "mt11-target@test.local"),
            ).fetchall()
            assert rows == [], role
            conn.rollback()

    # co_teacher and stranger teacher cannot enumerate users via lookup_teacher_by_email.
    for tid in (co_id, stranger_id):
        with with_identity(h.db.app_pool, Identity(tid, "teacher", tid)) as tx:
            rows = tx.execute(
                "select * from app.lookup_teacher_by_email(%s, %s)",
                (class_id, "mt11-target@test.local"),
            ).fetchall()
            assert rows == []

    # Owner and admin with valid app.user_id can look up the target email.
    for ident in (Identity(owner_id, "teacher", owner_id), Identity(admin_id, "admin", None)):
        with with_identity(h.db.app_pool, ident) as tx:
            rows = tx.execute(
                "select * from app.lookup_teacher_by_email(%s, %s)",
                (class_id, "mt11-target@test.local"),
            ).fetchall()
            assert len(rows) == 1
            assert rows[0]["email"] == "mt11-target@test.local"


def test_list_teachers_for_students_and_admin_and_co_teacher_invites_and_member_removal(
    h: Harness,
) -> None:
    h.create_user("mt12-admin@test.local", "admin")
    owner_id = h.create_user("mt12-owner@test.local", "teacher")
    co_id = h.create_user("mt12-co@test.local", "teacher")
    h.create_user("mt12-other@test.local", "teacher")

    admin = h.login("mt12-admin@test.local")
    owner = h.login("mt12-owner@test.local")
    co = h.login("mt12-co@test.local")
    other = h.login("mt12-other@test.local")

    class_id, [enrolled] = make_class_with_students(h, owner, 1)
    _, [outsider] = make_class_with_students(h, other, 1)
    assert _add_teacher(h, owner, class_id, "mt12-co@test.local").status == 201

    expected_roles = [(str(owner_id), "owner"), (str(co_id), "co_teacher")]

    # Enrolled student and admin can read GET /api/classes/{id}/teachers; unenrolled student gets 404.
    for cookie in (enrolled.cookie, admin):
        res = h.call(cookie, "GET", f"/api/classes/{class_id}/teachers")
        assert res.status == 200
        assert [(t["id"], t["role"]) for t in res.json] == expected_roles
    assert h.call(outsider.cookie, "GET", f"/api/classes/{class_id}/teachers").status == 404

    # co_teacher can create and disable an invite in the shared class.
    inv = h.call(co, "POST", f"/api/classes/{class_id}/invites", {"expiresInDays": 7})
    assert inv.status == 201
    assert h.call(co, "POST", f"/api/invites/{inv.json['id']}/disable").status == 204

    # co_teacher can remove an enrolled student from the shared class.
    assert h.call(co, "DELETE", f"/api/classes/{class_id}/members/{enrolled.id}").status == 204
    assert h.call(enrolled.cookie, "GET", f"/api/classes/{class_id}/teachers").status == 404
