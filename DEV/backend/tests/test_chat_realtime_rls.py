"""TDD tests for migration 0027_chat_realtime_helpers.sql: atomic seq, chat files RLS,
member names helper, and attachment position bound (#384).
"""

from dataclasses import dataclass
from uuid import UUID, uuid4

import psycopg
import pytest

from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure.db import with_identity
from npa_api.testing import TestDb


@dataclass
class ChatRtWorld:
    owner: Identity
    co_teacher: Identity
    outsider_teacher: Identity
    student: Identity
    announce_student: Identity
    mod_student: Identity
    outsider_student: Identity
    class_id: UUID
    channel_id: UUID
    chat_folder_id: UUID


@pytest.fixture(scope="module")
def w(db: TestDb) -> ChatRtWorld:
    owner_id = db.insert_user("rt-owner@test.local", "teacher")
    co_id = db.insert_user("rt-co@test.local", "teacher")
    other_t = db.insert_user("rt-other-t@test.local", "teacher")
    student_id = db.insert_user("rt-student@test.local", "student", owner_id)
    ann_id = db.insert_user("rt-ann@test.local", "student", owner_id)
    mod_id = db.insert_user("rt-mod@test.local", "student", owner_id)
    other_s = db.insert_user("rt-other-s@test.local", "student", other_t)

    owner = Identity(owner_id, "teacher", owner_id)
    co_teacher = Identity(co_id, "teacher", co_id)
    outsider_teacher = Identity(other_t, "teacher", other_t)
    student = Identity(student_id, "student", owner_id)
    announce_student = Identity(ann_id, "student", owner_id)
    mod_student = Identity(mod_id, "student", owner_id)
    outsider_student = Identity(other_s, "student", other_t)

    with with_identity(db.app_pool, owner) as tx:
        cls = tx.execute(
            "insert into classes (teacher_id, name) values (%s, 'RT Chat 101') returning id",
            (owner_id,),
        ).fetchone()
        assert cls is not None
        class_id: UUID = cls["id"]
        tx.execute(
            "insert into class_teachers (class_id, teacher_id, role) values (%s, %s, 'co_teacher')",
            (class_id, co_id),
        )
        for sid in (student_id, ann_id, mod_id):
            tx.execute(
                "insert into class_members (class_id, teacher_id, student_id) values (%s, %s, %s)",
                (class_id, owner_id, sid),
            )
        tx.execute(
            "update class_members set permissions = array['chat.announce'] "
            "where class_id = %s and student_id = %s",
            (class_id, ann_id),
        )
        tx.execute(
            "update class_members set permissions = array['chat.moderate'] "
            "where class_id = %s and student_id = %s",
            (class_id, mod_id),
        )
        ch = tx.execute("select id from channels where class_id = %s", (class_id,)).fetchone()
        assert ch is not None
        channel_id: UUID = ch["id"]
        folder = tx.execute(
            "select id from class_folders where class_id = %s and system_key = 'chat_files'",
            (class_id,),
        ).fetchone()
        assert folder is not None
        chat_folder_id: UUID = folder["id"]

    return ChatRtWorld(
        owner=owner,
        co_teacher=co_teacher,
        outsider_teacher=outsider_teacher,
        student=student,
        announce_student=announce_student,
        mod_student=mod_student,
        outsider_student=outsider_student,
        class_id=class_id,
        channel_id=channel_id,
        chat_folder_id=chat_folder_id,
    )


def test_next_channel_seq_atomic_and_respects_membership_and_mute(db: TestDb, w: ChatRtWorld) -> None:
    # Outsiders and unset app.user_id() get NULL and do not increment last_seq
    for outsider in (w.outsider_teacher, w.outsider_student):
        with with_identity(db.app_pool, outsider) as tx:
            row = tx.execute("select app.next_channel_seq(%s) as s", (w.channel_id,)).fetchone()
            assert row == {"s": None}

    for role in ("npa_teacher", "npa_student"):
        with db.app_pool.connection() as conn:
            conn.execute(f"set local role {role}")
            row = conn.execute("select app.next_channel_seq(%s) as s", (w.channel_id,)).fetchone()
            assert row == {"s": None}
            conn.rollback()

    # Teacher and student increment atomically
    with with_identity(db.app_pool, w.owner) as tx:
        assert tx.execute("select app.next_channel_seq(%s) as s", (w.channel_id,)).fetchone() == {"s": 1}
    with with_identity(db.app_pool, w.student) as tx:
        assert tx.execute("select app.next_channel_seq(%s) as s", (w.channel_id,)).fetchone() == {"s": 2}

    # Mute channel: regular student gets NULL, teacher and chat.announce student succeed
    with with_identity(db.app_pool, w.owner) as tx:
        tx.execute("update channels set muted_for_students = true where id = %s", (w.channel_id,))
    try:
        with with_identity(db.app_pool, w.student) as tx:
            row = tx.execute("select app.next_channel_seq(%s) as s", (w.channel_id,)).fetchone()
            assert row == {"s": None}
        with with_identity(db.app_pool, w.announce_student) as tx:
            assert tx.execute("select app.next_channel_seq(%s) as s", (w.channel_id,)).fetchone() == {"s": 3}
        with with_identity(db.app_pool, w.co_teacher) as tx:
            assert tx.execute("select app.next_channel_seq(%s) as s", (w.channel_id,)).fetchone() == {"s": 4}
    finally:
        with with_identity(db.app_pool, w.owner) as tx:
            tx.execute("update channels set muted_for_students = false where id = %s", (w.channel_id,))


def test_chat_files_rls_allows_member_chat_upload_and_scoped_delete(db: TestDb, w: ChatRtWorld) -> None:
    file_id = uuid4()
    storage_key = f"classes/{w.class_id}/{file_id}.pdf"

    # Regular student can lock class quota for chat and insert source='chat' into File từ Chat
    with with_identity(db.app_pool, w.student) as tx:
        quota = tx.execute("select app.lock_class_for_chat_quota(%s) as q", (w.class_id,)).fetchone()
        assert quota is not None and int(quota["q"]) > 0
        tx.execute(
            """insert into class_files
                 (id, class_id, folder_id, uploader_id, filename, mime_type, size_bytes, storage_key, source)
               values (%s, %s, %s, %s, 'notes.pdf', 'application/pdf', 123, %s, 'chat')""",
            (file_id, w.class_id, w.chat_folder_id, w.student.user_id, storage_key),
        )

    # Regular student CANNOT insert source='chat' outside File từ Chat (folder_id = null)
    with (
        pytest.raises(psycopg.Error, match="row-level security"),
        with_identity(db.app_pool, w.student) as tx,
    ):
        tx.execute(
            """insert into class_files
                 (id, class_id, folder_id, uploader_id, filename, mime_type, size_bytes, storage_key, source)
               values (%s, %s, null, %s, 'bad.pdf', 'application/pdf', 123, %s, 'chat')""",
            (uuid4(), w.class_id, w.student.user_id, f"classes/{w.class_id}/bad.pdf"),
        )

    # Outsider cannot lock chat quota, insert chat file, or probe is_chat_files_folder
    with with_identity(db.app_pool, w.outsider_student) as tx:
        q_row = tx.execute("select app.lock_class_for_chat_quota(%s) as q", (w.class_id,)).fetchone()
        assert q_row == {"q": None}
        f_row = tx.execute(
            "select app.is_chat_files_folder(%s, %s) as ok", (w.chat_folder_id, w.class_id)
        ).fetchone()
        assert f_row == {"ok": False}

    with with_identity(db.app_pool, w.outsider_teacher) as tx:
        f_row = tx.execute(
            "select app.is_chat_files_folder(%s, %s) as ok", (w.chat_folder_id, w.class_id)
        ).fetchone()
        assert f_row == {"ok": False}

    for role in ("npa_teacher", "npa_student"):
        with db.app_pool.connection() as conn:
            conn.execute(f"set local role {role}")
            f_row = conn.execute(
                "select app.is_chat_files_folder(%s, %s) as ok", (w.chat_folder_id, w.class_id)
            ).fetchone()
            assert f_row == {"ok": False}
            conn.rollback()

    # Another regular student (without chat.moderate) cannot delete student's chat file
    with with_identity(db.app_pool, w.announce_student) as tx:
        deleted = tx.execute("delete from class_files where id = %s returning id", (file_id,)).fetchall()
        assert deleted == []

    # Student with chat.moderate CAN delete student's chat file
    with with_identity(db.app_pool, w.mod_student) as tx:
        deleted = tx.execute("delete from class_files where id = %s returning id", (file_id,)).fetchall()
        assert deleted == [{"id": file_id}]


def test_class_member_names_helper_and_attachment_position_cap(db: TestDb, w: ChatRtWorld) -> None:
    # Member gets names without emails; outsider and unset user get 0 rows
    with with_identity(db.app_pool, w.student) as tx:
        names = tx.execute(
            "select user_id, display_name, role from app.class_member_names(%s)",
            (w.class_id,),
        ).fetchall()
        assert len(names) == 5
        assert {r["user_id"] for r in names} == {
            w.owner.user_id,
            w.co_teacher.user_id,
            w.student.user_id,
            w.announce_student.user_id,
            w.mod_student.user_id,
        }

    with with_identity(db.app_pool, w.outsider_student) as tx:
        assert tx.execute("select * from app.class_member_names(%s)", (w.class_id,)).fetchall() == []

    # Attachment position > 4 rejected by DB check constraint
    with with_identity(db.app_pool, w.owner) as tx:
        msg_id = uuid4()
        seq = tx.execute("select app.next_channel_seq(%s) as s", (w.channel_id,)).fetchone()
        assert seq is not None
        tx.execute(
            "insert into messages (id, channel_id, sender_id, sender_kind, seq, body) "
            "values (%s, %s, %s, 'user', %s, 'pos')",
            (msg_id, w.channel_id, w.owner.user_id, seq["s"]),
        )
        fid = uuid4()
        tx.execute(
            """insert into class_files
                 (id, class_id, folder_id, uploader_id, filename, mime_type, size_bytes, storage_key, source)
               values (%s, %s, %s, %s, 'p.pdf', 'application/pdf', 10, %s, 'chat')""",
            (fid, w.class_id, w.chat_folder_id, w.owner.user_id, f"classes/{w.class_id}/{fid}.pdf"),
        )
        with pytest.raises(psycopg.errors.CheckViolation):
            tx.execute(
                "insert into message_attachments (message_id, file_id, position) values (%s, %s, 5)",
                (msg_id, fid),
            )


def test_class_member_profiles_helper_returns_avatars_and_hides_from_outsiders(
    db: TestDb, w: ChatRtWorld
) -> None:
    teacher_avatar = "https://lh3.googleusercontent.com/a/rls-owner=s96-c"
    student_avatar = "https://lh3.googleusercontent.com/a/rls-student=s96-c"
    with db.owner_pool.connection() as conn:
        conn.execute("update users set avatar_url = %s where id = %s", (teacher_avatar, w.owner.user_id))
        conn.execute("update users set avatar_url = %s where id = %s", (student_avatar, w.student.user_id))
        conn.commit()

    # Enrolled student gets (user_id, display_name, role, avatar_url) with no email/phone columns
    with with_identity(db.app_pool, w.student) as tx:
        rows = tx.execute("select * from app.class_member_profiles(%s)", (w.class_id,)).fetchall()
        assert len(rows) == 5
        assert set(rows[0].keys()) == {"user_id", "display_name", "role", "avatar_url"}
        by_uid = {r["user_id"]: r["avatar_url"] for r in rows}
        assert by_uid[w.owner.user_id] == teacher_avatar
        assert by_uid[w.student.user_id] == student_avatar
        assert by_uid[w.co_teacher.user_id] is None

    # Outsider and unset app.user_id() get 0 rows
    with with_identity(db.app_pool, w.outsider_student) as tx:
        assert tx.execute("select * from app.class_member_profiles(%s)", (w.class_id,)).fetchall() == []

    for role in ("npa_teacher", "npa_student"):
        with db.app_pool.connection() as conn:
            conn.execute(f"set local role {role}")
            assert conn.execute("select * from app.class_member_profiles(%s)", (w.class_id,)).fetchall() == []
            conn.rollback()
