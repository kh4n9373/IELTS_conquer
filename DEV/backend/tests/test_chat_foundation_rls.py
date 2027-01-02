"""TDD tests for migration 0026_class_chat_foundation.sql: default channels, constraints, and RLS (#383)."""

from dataclasses import dataclass
from uuid import UUID, uuid4

import psycopg
import pytest

from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure.db import with_identity
from npa_api.testing import TestDb

CHAT_TABLES = (
    "channels",
    "channel_reads",
    "messages",
    "message_attachments",
    "message_reactions",
)


@dataclass
class ChatWorld:
    owner: Identity
    co_teacher: Identity
    outsider_teacher: Identity
    student: Identity
    outsider_student: Identity
    class_id: UUID


@pytest.fixture(scope="module")
def cw(db: TestDb) -> ChatWorld:
    owner_id = db.insert_user("chat-owner@test.local", "teacher")
    co_id = db.insert_user("chat-co@test.local", "teacher")
    other_t = db.insert_user("chat-other-t@test.local", "teacher")
    student_id = db.insert_user("chat-student@test.local", "student", owner_id)
    other_s = db.insert_user("chat-other-s@test.local", "student", other_t)

    owner = Identity(owner_id, "teacher", owner_id)
    co_teacher = Identity(co_id, "teacher", co_id)
    outsider_teacher = Identity(other_t, "teacher", other_t)
    student = Identity(student_id, "student", owner_id)
    outsider_student = Identity(other_s, "student", other_t)

    with with_identity(db.app_pool, owner) as tx:
        row = tx.execute(
            "insert into classes (teacher_id, name) values (%s, 'Chat 101') returning id",
            (owner_id,),
        ).fetchone()
        assert row is not None
        class_id: UUID = row["id"]
        tx.execute(
            "insert into class_teachers (class_id, teacher_id, role) values (%s, %s, 'co_teacher')",
            (class_id, co_id),
        )
        tx.execute(
            "insert into class_members (class_id, teacher_id, student_id) values (%s, %s, %s)",
            (class_id, owner_id, student_id),
        )

    return ChatWorld(owner, co_teacher, outsider_teacher, student, outsider_student, class_id)


def test_new_class_auto_provisions_default_chung_channel(db: TestDb, cw: ChatWorld) -> None:
    with with_identity(db.app_pool, cw.owner) as tx:
        rows = tx.execute(
            "select slug, name, is_default, muted_for_students, last_seq from channels where class_id = %s",
            (cw.class_id,),
        ).fetchall()
    assert rows == [
        {
            "slug": "general",
            "name": "Chung",
            "is_default": True,
            "muted_for_students": False,
            "last_seq": 0,
        }
    ]


@pytest.mark.parametrize("table", CHAT_TABLES)
def test_chat_tables_deny_npa_app_and_return_zero_rows_without_user_id(
    db: TestDb, cw: ChatWorld, table: str
) -> None:
    with pytest.raises(psycopg.Error, match="permission denied"), db.app_pool.connection() as conn:
        conn.execute(f"select 1 from {table} limit 1")

    for role in ("npa_teacher", "npa_student", "npa_admin"):
        with db.app_pool.connection() as conn:
            conn.execute(f"set local role {role}")
            assert conn.execute(f"select 1 from {table} limit 1").fetchall() == []
            conn.rollback()


def test_channel_and_message_rls_isolates_tenants_and_allows_members(db: TestDb, cw: ChatWorld) -> None:
    with with_identity(db.app_pool, cw.owner) as tx:
        ch = tx.execute("select id from channels where class_id = %s", (cw.class_id,)).fetchone()
        assert ch is not None
        channel_id: UUID = ch["id"]
        msg_id = uuid4()
        client_id = uuid4()
        tx.execute(
            """insert into messages (id, channel_id, sender_id, sender_kind, client_msg_id, seq, body)
               values (%s, %s, %s, 'user', %s, 1, 'Hello class reading')""",
            (msg_id, channel_id, cw.owner.user_id, client_id),
        )
        # Idempotency constraint on (channel_id, sender_id, client_msg_id)
        with pytest.raises(psycopg.errors.UniqueViolation):
            tx.execute("savepoint dup_client")
            tx.execute(
                """insert into messages (id, channel_id, sender_id, sender_kind, client_msg_id, seq, body)
                   values (%s, %s, %s, 'user', %s, 2, 'Duplicate')""",
                (uuid4(), channel_id, cw.owner.user_id, client_id),
            )
        tx.execute("rollback to savepoint dup_client")
        # Full-text search tsvector generated automatically
        found = tx.execute(
            """select id from messages
               where channel_id = %s and search_tsv @@ plainto_tsquery('simple', 'reading')""",
            (channel_id,),
        ).fetchall()
        assert [r["id"] for r in found] == [msg_id]

    # Co-teacher and enrolled student see the channel and message
    for member in (cw.co_teacher, cw.student):
        with with_identity(db.app_pool, member) as tx:
            assert tx.execute("select id from channels where id = %s", (channel_id,)).fetchall() == [
                {"id": channel_id}
            ]
            assert tx.execute("select id from messages where id = %s", (msg_id,)).fetchall() == [
                {"id": msg_id}
            ]

    # Outsider teacher and outsider student see nothing
    for outsider in (cw.outsider_teacher, cw.outsider_student):
        with with_identity(db.app_pool, outsider) as tx:
            assert tx.execute("select id from channels where id = %s", (channel_id,)).fetchall() == []
            assert tx.execute("select id from messages where id = %s", (msg_id,)).fetchall() == []

    # Channel reads & reactions are scoped to member and own user_id
    with with_identity(db.app_pool, cw.student) as tx:
        tx.execute(
            "insert into channel_reads (channel_id, user_id, last_read_seq) values (%s, %s, 1)",
            (channel_id, cw.student.user_id),
        )
        tx.execute(
            "insert into message_reactions (message_id, user_id, emoji) values (%s, %s, '👍')",
            (msg_id, cw.student.user_id),
        )
    with with_identity(db.app_pool, cw.outsider_student) as tx:
        assert tx.execute("select * from channel_reads where channel_id = %s", (channel_id,)).fetchall() == []
        assert tx.execute("select * from message_reactions where message_id = %s", (msg_id,)).fetchall() == []
