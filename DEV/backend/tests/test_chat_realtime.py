"""TDD tests for realtime group chat (#384): WS send + idempotency, cursor history/sync,
full-text search, O(1) unread count, attachments (<=5, magic bytes, quota, File từ Chat, MinIO cleanup),
reply/edit/delete/pin/reactions, mute + chat.announce, chat.moderate, Redis rate limit, exam lock, archived.
"""

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from test_chat_api_events import _assign_and_enroll, _make_published_test

from conftest import Harness
from npa_api.testing import url_for
from npa_chat.app import build_chat_app
from npa_chat.db import open_async_pool
from npa_chat.redis_client import InMemoryChatRedis

PUBLIC_URL = "https://panxg.test"


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self.current = start
        self.mono = 1000.0

    def now(self) -> datetime:
        return self.current

    def monotonic(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.current = self.current + timedelta(seconds=seconds)
        self.mono += seconds


class FakeFileStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.deleted: list[str] = []

    def put(self, key: str, path: Path) -> None:
        self.objects[key] = path.read_bytes()

    def get(self, key: str, path: Path) -> None:
        path.write_bytes(self.objects[key])

    def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.objects.pop(key, None)

    def delete_object(self, key: str) -> None:
        self.delete(key)

    def signed_url(self, key: str, seconds: int) -> str:
        return f"https://minio.test/{key}?exp={seconds}"

    def presign_get(
        self, key: str, expires_seconds: int, content_disposition: str | None = None
    ) -> str:
        return f"https://minio.test/{key}?exp={expires_seconds}"


@pytest.fixture
def chat_env(h: Harness) -> Iterator[tuple[TestClient, InMemoryChatRedis, FakeClock, FakeFileStore]]:
    clock = FakeClock(h.now)
    redis = InMemoryChatRedis(monotonic=clock.monotonic)
    store = FakeFileStore()
    pool = open_async_pool(url_for(h.db.name, "npa_app"), max_size=5, open_immediately=False)
    app = build_chat_app(pool=pool, redis=redis, public_url=PUBLIC_URL, now=clock.now, store=store)
    with TestClient(app) as client:
        yield client, redis, clock, store


def _ticket(client: TestClient, cookie: str) -> str:
    res = client.post("/api/class-chat/ws-ticket", headers={"cookie": cookie, "origin": PUBLIC_URL})
    assert res.status_code == 200, res.text
    return str(res.json()["ticket"])


def _setup_class_with_students(h: Harness, prefix: str) -> dict[str, Any]:
    t_id = h.create_user(f"{prefix}-t@test.local", "teacher")
    s1_id = h.create_user(f"{prefix}-s1@test.local", "student", t_id)
    s2_id = h.create_user(f"{prefix}-s2@test.local", "student", t_id)
    outsider_id = h.create_user(f"{prefix}-out@test.local", "student", t_id)
    tc = h.login(f"{prefix}-t@test.local")
    s1c = h.login(f"{prefix}-s1@test.local")
    s2c = h.login(f"{prefix}-s2@test.local")
    outc = h.login(f"{prefix}-out@test.local")

    cls_id: str = h.call(tc, "POST", "/api/classes", {"name": f"Class {prefix}"}).json["id"]
    code: str = h.call(tc, "POST", f"/api/classes/{cls_id}/invites", {"expiresInDays": 7}).json["code"]
    h.call(s1c, "POST", f"/api/invites/{code}/join")
    h.call(s2c, "POST", f"/api/invites/{code}/join")
    return {
        "teacher_id": t_id,
        "s1_id": s1_id,
        "s2_id": s2_id,
        "outsider_id": outsider_id,
        "tc": tc,
        "s1c": s1c,
        "s2c": s2c,
        "outc": outc,
        "class_id": cls_id,
    }


def _drain_until(ws: Any, expected_type: str, limit: int = 30) -> dict[str, Any]:
    for _ in range(limit):
        msg: dict[str, Any] = ws.receive_json()
        if msg.get("type") == expected_type:
            return msg
    raise AssertionError(f"Did not receive event {expected_type}")


def _owner_exec(h: Harness, sql: str, params: tuple[Any, ...]) -> None:
    with h.db.owner_pool.connection() as conn:
        conn.execute(sql, params)
        conn.commit()


def test_ws_send_uuidv7_monotonic_seq_broadcast_and_idempotency_retry(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock, FakeFileStore]
) -> None:
    client, _, _, _ = chat_env
    env = _setup_class_with_students(h, "send")
    tc, s1c = env["tc"], env["s1c"]

    with (
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={_ticket(client, tc)}", headers={"origin": PUBLIC_URL}
        ) as ws_t,
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={_ticket(client, s1c)}", headers={"origin": PUBLIC_URL}
        ) as ws_s1,
    ):
        t_hello = ws_t.receive_json()
        ws_s1.receive_json()
        ch_id = t_hello["channels"][0]["id"]

        c1 = str(uuid4())
        ws_t.send_json({"type": "message.send", "channelId": ch_id, "clientMsgId": c1, "body": "Hello class"})
        ack1 = _drain_until(ws_t, "message.ack")
        assert ack1["clientMsgId"] == c1
        assert ack1["seq"] == 1
        msg1_uuid = UUID(ack1["messageId"])
        assert msg1_uuid.version == 7

        # Broadcast reaches classmate
        created_s1 = _drain_until(ws_s1, "message.created")
        assert created_s1["message"]["id"] == ack1["messageId"]
        assert created_s1["message"]["seq"] == 1
        assert created_s1["message"]["body"] == "Hello class"

        # Retry same client_msg_id -> returns exact same ack, does NOT increment seq or duplicate row
        ws_t.send_json({"type": "message.send", "channelId": ch_id, "clientMsgId": c1, "body": "Hello class"})
        ack1_retry = _drain_until(ws_t, "message.ack")
        assert ack1_retry["messageId"] == ack1["messageId"]
        assert ack1_retry["seq"] == 1

        # Second distinct message gets seq=2 and time-ordered UUIDv7 > first
        c2 = str(uuid4())
        ws_s1.send_json({"type": "message.send", "channelId": ch_id, "clientMsgId": c2, "body": "Hi teacher"})
        ack2 = _drain_until(ws_s1, "message.ack")
        assert ack2["seq"] == 2
        msg2_uuid = UUID(ack2["messageId"])
        assert msg2_uuid.version == 7
        assert msg2_uuid.int > msg1_uuid.int

        count = h.owner_rows("select count(*) as n from messages where channel_id = %s", (ch_id,))[0]["n"]
        assert count == 2
        last_seq = h.owner_rows("select last_seq from channels where id = %s", (ch_id,))[0]["last_seq"]
        assert last_seq == 2


def test_cursor_history_reconnect_sync_full_text_search_and_unread_count(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock, FakeFileStore]
) -> None:
    client, _, _, _ = chat_env
    env = _setup_class_with_students(h, "hist")
    tc, s1c, outc = env["tc"], env["s1c"], env["outc"]

    ch_res = client.get("/api/class-chat/channels", headers={"cookie": tc})
    assert ch_res.status_code == 200
    ch_id = ch_res.json()["channels"][0]["id"]

    bodies = [
        "Welcome to IELTS reading",
        "Homework passage one",
        "Vocabulary list for tomorrow",
        "Check your reading answers",
        "See you in class",
    ]
    with client.websocket_connect(
        f"/api/class-chat/ws?ticket={_ticket(client, tc)}", headers={"origin": PUBLIC_URL}
    ) as ws_t:
        ws_t.receive_json()
        for body in bodies:
            ws_t.send_json(
                {"type": "message.send", "channelId": ch_id, "clientMsgId": str(uuid4()), "body": body}
            )
            _drain_until(ws_t, "message.ack")

    # Latest 2 messages (seq 4, 5)
    latest = client.get(f"/api/class-chat/channels/{ch_id}/messages?limit=2", headers={"cookie": s1c})
    assert latest.status_code == 200
    assert [m["seq"] for m in latest.json()["messages"]] == [4, 5]
    assert latest.json()["hasMore"] is True

    # Older cursor before_seq=4 -> [2, 3]
    older = client.get(
        f"/api/class-chat/channels/{ch_id}/messages?before_seq=4&limit=2", headers={"cookie": s1c}
    )
    assert older.status_code == 200
    assert [m["seq"] for m in older.json()["messages"]] == [2, 3]

    # Reconnect sync after_seq=2 -> [3, 4, 5]
    synced = client.get(
        f"/api/class-chat/channels/{ch_id}/messages?after_seq=2&limit=50", headers={"cookie": s1c}
    )
    assert synced.status_code == 200
    assert [m["seq"] for m in synced.json()["messages"]] == [3, 4, 5]

    # Full-text search via search_tsv
    searched = client.get(
        f"/api/class-chat/channels/{ch_id}/messages?q=reading", headers={"cookie": s1c}
    )
    assert searched.status_code == 200
    assert [m["seq"] for m in searched.json()["messages"]] == [1, 4]

    # O(1) unread count: initially 5 unread for student
    ch_s1 = client.get("/api/class-chat/channels", headers={"cookie": s1c}).json()["channels"][0]
    assert ch_s1["lastSeq"] == 5
    assert ch_s1["lastReadSeq"] == 0
    assert ch_s1["unreadCount"] == 5

    # Mark read up to 3 -> unread = 2
    r1 = client.post(
        f"/api/class-chat/channels/{ch_id}/read",
        headers={"cookie": s1c},
        json={"last_read_seq": 3},
    )
    assert r1.status_code == 200
    assert r1.json()["lastReadSeq"] == 3
    assert r1.json()["unreadCount"] == 2

    # Monotonic: passing 1 does NOT move last_read_seq backwards
    r2 = client.post(
        f"/api/class-chat/channels/{ch_id}/read",
        headers={"cookie": s1c},
        json={"last_read_seq": 1},
    )
    assert r2.status_code == 200
    assert r2.json()["lastReadSeq"] == 3
    assert r2.json()["unreadCount"] == 2

    # Marking >= last_seq yields 0 unread
    r3 = client.post(
        f"/api/class-chat/channels/{ch_id}/read",
        headers={"cookie": s1c},
        json={"last_read_seq": 99},
    )
    assert r3.status_code == 200
    assert r3.json()["lastReadSeq"] == 5
    assert r3.json()["unreadCount"] == 0

    # Non-member gets 404
    assert (
        client.get(f"/api/class-chat/channels/{ch_id}/messages", headers={"cookie": outc}).status_code == 404
    )
    assert (
        client.post(
            f"/api/class-chat/channels/{ch_id}/read",
            headers={"cookie": outc},
            json={"last_read_seq": 1},
        ).status_code
        == 404
    )


PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def test_attachments_magic_bytes_quota_max5_file_tu_chat_sync_and_minio_cleanup(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock, FakeFileStore]
) -> None:
    client, _, _, store = chat_env
    env = _setup_class_with_students(h, "att")
    tc, s1c, cls_id = env["tc"], env["s1c"], env["class_id"]

    # Create a second class for cross-tenant attachment check
    other_cls_id: str = h.call(tc, "POST", "/api/classes", {"name": "Other Class"}).json["id"]
    channels = client.get("/api/class-chat/channels", headers={"cookie": tc}).json()["channels"]
    ch_id = next(c["id"] for c in channels if c["classId"] == cls_id)
    other_ch_id = next(c["id"] for c in channels if c["classId"] == other_cls_id)

    # Reject dangerous file types (SVG / HTML / EXE / fake PDF)
    for bad_name, bad_bytes in [
        ("xss.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"),
        ("page.html", b"<!doctype html><html><body>hi</body></html>"),
        ("evil.exe", b"MZ\x90\x00\x03\x00"),
        ("fake.pdf", b"<html>not a pdf</html>"),
    ]:
        bad = client.post(
            f"/api/class-chat/channels/{ch_id}/attachments",
            headers={"cookie": s1c},
            files={"file": (bad_name, bad_bytes, "application/pdf")},
        )
        assert (bad.status_code, bad.json()) == (400, {"error": "unsupported_file_type"})

    # Reject > 5 files in a single multipart upload
    six_files = [("files", (f"f{i}.pdf", PDF_BYTES, "application/pdf")) for i in range(6)]
    too_many_upload = client.post(
        f"/api/class-chat/channels/{ch_id}/attachments",
        headers={"cookie": s1c},
        files=six_files,
    )
    assert (too_many_upload.status_code, too_many_upload.json()) == (400, {"error": "too_many_attachments"})

    # Upload 5 valid files as student -> saved in class_files with source='chat' under `File từ Chat`
    uploaded_ids: list[str] = []
    for i in range(5):
        payload = PDF_BYTES if i % 2 == 0 else PNG_BYTES
        name = f"doc{i}.pdf" if i % 2 == 0 else f"img{i}.png"
        up = client.post(
            f"/api/class-chat/channels/{ch_id}/attachments",
            headers={"cookie": s1c},
            files={"file": (name, payload, "application/octet-stream")},
        )
        assert up.status_code == 201, up.text
        data = up.json()
        assert data["source"] == "chat"
        uploaded_ids.append(data["id"])

    # Verify stored under system folder `File từ Chat`
    chat_folder = h.owner_rows(
        "select id from class_folders where class_id = %s and system_key = 'chat_files'",
        (cls_id,),
    )[0]["id"]
    file_rows = h.owner_rows(
        "select id, folder_id, source, storage_key from class_files where class_id = %s",
        (cls_id,),
    )
    assert len(file_rows) == 5
    assert all(r["folder_id"] == chat_folder and r["source"] == "chat" for r in file_rows)

    # Upload 1 file in other class for cross-tenant check
    other_file_id = client.post(
        f"/api/class-chat/channels/{other_ch_id}/attachments",
        headers={"cookie": tc},
        files={"file": ("other.pdf", PDF_BYTES, "application/pdf")},
    ).json()["id"]

    # Extra 6th file in same class to test > 5 attachmentIds on WS message
    extra_file_id = client.post(
        f"/api/class-chat/channels/{ch_id}/attachments",
        headers={"cookie": s1c},
        files={"file": ("extra.pdf", PDF_BYTES, "application/pdf")},
    ).json()["id"]

    # Another user's uploaded chat file in the same class (must not be hijackable by s1)
    teacher_chat_file_id = client.post(
        f"/api/class-chat/channels/{ch_id}/attachments",
        headers={"cookie": tc},
        files={"file": ("teacher.pdf", PDF_BYTES, "application/pdf")},
    ).json()["id"]

    # A `source = 'library'` file in the same class (must not be attachable to a chat message)
    library_file_id = str(uuid4())
    _owner_exec(
        h,
        "insert into class_files (id, class_id, folder_id, uploader_id, filename, mime_type, "
        "size_bytes, storage_key, source) values (%s, %s, null, %s, 'lib.pdf', 'application/pdf', "
        "50, %s, 'library')",
        (library_file_id, cls_id, env["s1_id"], f"classes/{cls_id}/{library_file_id}.pdf"),
    )

    with client.websocket_connect(
        f"/api/class-chat/ws?ticket={_ticket(client, s1c)}", headers={"origin": PUBLIC_URL}
    ) as ws_s1:
        ws_s1.receive_json()

        # 6 attachments rejected on WS
        ws_s1.send_json(
            {
                "type": "message.send",
                "channelId": ch_id,
                "clientMsgId": str(uuid4()),
                "body": "Too many",
                "attachmentIds": [*uploaded_ids, extra_file_id],
            }
        )
        err6 = _drain_until(ws_s1, "error")
        assert err6["code"] == "too_many_attachments"

        # Cross-tenant attachment rejected on WS
        ws_s1.send_json(
            {
                "type": "message.send",
                "channelId": ch_id,
                "clientMsgId": str(uuid4()),
                "body": "Cross tenant",
                "attachmentIds": [other_file_id],
            }
        )
        err_cross = _drain_until(ws_s1, "error")
        assert err_cross["code"] == "invalid_attachment"

        # Another user's uploaded chat file rejected on WS
        ws_s1.send_json(
            {
                "type": "message.send",
                "channelId": ch_id,
                "clientMsgId": str(uuid4()),
                "body": "Hijack other uploader",
                "attachmentIds": [teacher_chat_file_id],
            }
        )
        assert _drain_until(ws_s1, "error")["code"] == "invalid_attachment"

        # Library file (source = 'library') rejected on WS
        ws_s1.send_json(
            {
                "type": "message.send",
                "channelId": ch_id,
                "clientMsgId": str(uuid4()),
                "body": "Attach library file",
                "attachmentIds": [library_file_id],
            }
        )
        assert _drain_until(ws_s1, "error")["code"] == "invalid_attachment"

        # 5 attachments succeed
        ws_s1.send_json(
            {
                "type": "message.send",
                "channelId": ch_id,
                "clientMsgId": str(uuid4()),
                "body": "Five files",
                "attachmentIds": uploaded_ids,
            }
        )
        ack = _drain_until(ws_s1, "message.ack")
        msg_id = ack["messageId"]

        # Re-attaching an already-attached chat file rejected on WS
        ws_s1.send_json(
            {
                "type": "message.send",
                "channelId": ch_id,
                "clientMsgId": str(uuid4()),
                "body": "Re-attach existing",
                "attachmentIds": [uploaded_ids[0]],
            }
        )
        assert _drain_until(ws_s1, "error")["code"] == "invalid_attachment"

    # History returns all 5 attachments in position order
    msgs = client.get(f"/api/class-chat/channels/{ch_id}/messages", headers={"cookie": tc}).json()["messages"]
    assert len(msgs) == 1
    assert [a["fileId"] for a in msgs[0]["attachments"]] == uploaded_ids

    # Delete message -> deletes message_attachments, class_files, AND MinIO objects!
    storage_keys_before = {
        r["storage_key"]
        for r in h.owner_rows("select storage_key from class_files where id = any(%s)", (uploaded_ids,))
    }
    assert len(storage_keys_before) == 5
    del_res = client.delete(f"/api/class-chat/messages/{msg_id}", headers={"cookie": s1c})
    assert del_res.status_code == 200
    assert storage_keys_before.issubset(set(store.deleted))
    assert h.owner_rows("select id from class_files where id = any(%s)", (uploaded_ids,)) == []

    # Quota enforcement: shrink class quota below PDF size -> 413 class_quota_exceeded
    _owner_exec(h, "update classes set storage_quota_bytes = 10 where id = %s", (cls_id,))
    over = client.post(
        f"/api/class-chat/channels/{ch_id}/attachments",
        headers={"cookie": s1c},
        files={"file": ("over.pdf", PDF_BYTES, "application/pdf")},
    )
    assert (over.status_code, over.json()) == (413, {"error": "class_quota_exceeded"})


def test_reply_edit_delete_pin_reactions_mute_and_delegated_permissions(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock, FakeFileStore]
) -> None:
    client, _, _, _ = chat_env
    env = _setup_class_with_students(h, "mod")
    tc, s1c, s2c, cls_id = env["tc"], env["s1c"], env["s2c"], env["class_id"]
    s2_id = env["s2_id"]

    # Create a second class to test cross-channel reply rejection
    other_cls_id: str = h.call(tc, "POST", "/api/classes", {"name": "Other Mod"}).json["id"]
    channels = client.get("/api/class-chat/channels", headers={"cookie": tc}).json()["channels"]
    ch_id = next(c["id"] for c in channels if c["classId"] == cls_id)
    other_ch_id = next(c["id"] for c in channels if c["classId"] == other_cls_id)

    with (
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={_ticket(client, tc)}", headers={"origin": PUBLIC_URL}
        ) as ws_t,
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={_ticket(client, s1c)}", headers={"origin": PUBLIC_URL}
        ) as ws_s1,
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={_ticket(client, s2c)}", headers={"origin": PUBLIC_URL}
        ) as ws_s2,
    ):
        ws_t.receive_json()
        ws_s1.receive_json()
        ws_s2.receive_json()

        # Teacher sends root message in main channel + a message in other channel
        ws_t.send_json(
            {"type": "message.send", "channelId": ch_id, "clientMsgId": str(uuid4()), "body": "Root"}
        )
        root_id = _drain_until(ws_t, "message.ack")["messageId"]
        _drain_until(ws_t, "message.created")
        _drain_until(ws_s1, "message.created")
        _drain_until(ws_s2, "message.created")

        ws_t.send_json(
            {"type": "message.send", "channelId": other_ch_id, "clientMsgId": str(uuid4()), "body": "Other"}
        )
        other_msg_id = _drain_until(ws_t, "message.ack")["messageId"]
        _drain_until(ws_t, "message.created")

        # Cross-channel reply rejected
        ws_s1.send_json(
            {
                "type": "message.send",
                "channelId": ch_id,
                "clientMsgId": str(uuid4()),
                "body": "Bad reply",
                "replyToId": other_msg_id,
            }
        )
        assert _drain_until(ws_s1, "error")["code"] == "invalid_reply_target"

        # Same-channel reply succeeds with reply preview
        ws_s1.send_json(
            {
                "type": "message.send",
                "channelId": ch_id,
                "clientMsgId": str(uuid4()),
                "body": "My reply",
                "replyToId": root_id,
            }
        )
        reply_id = _drain_until(ws_s1, "message.ack")["messageId"]
        reply_evt = _drain_until(ws_t, "message.created")
        assert reply_evt["message"]["replyTo"]["id"] == root_id
        assert reply_evt["message"]["replyTo"]["body"] == "Root"

        # Edit own message succeeds + broadcasts message.updated; editing other's -> 403
        assert (
            client.patch(
                f"/api/class-chat/messages/{root_id}", headers={"cookie": s1c}, json={"body": "hack"}
            ).status_code
            == 403
        )
        ed = client.patch(
            f"/api/class-chat/messages/{reply_id}", headers={"cookie": s1c}, json={"body": "Edited reply"}
        )
        assert ed.status_code == 200
        assert ed.json()["body"] == "Edited reply"
        assert ed.json()["editedAt"] is not None
        upd_evt = _drain_until(ws_t, "message.updated")
        assert upd_evt["message"]["body"] == "Edited reply"

        # Reactions: 5 allowed emojis toggle on/off; invalid emoji rejected
        bad_r = client.post(
            f"/api/class-chat/messages/{root_id}/reactions", headers={"cookie": s1c}, json={"emoji": "💀"}
        )
        assert (bad_r.status_code, bad_r.json()) == (400, {"error": "invalid_emoji"})

        for emoji in ("👍", "❤️", "😂", "🙏", "🔥"):
            r_on = client.post(
                f"/api/class-chat/messages/{root_id}/reactions",
                headers={"cookie": s1c},
                json={"emoji": emoji},
            )
            assert r_on.status_code == 200 and r_on.json()["reacted"] is True
            _drain_until(ws_t, "reaction.updated")
        r_off = client.post(
            f"/api/class-chat/messages/{root_id}/reactions", headers={"cookie": s1c}, json={"emoji": "👍"}
        )
        assert r_off.status_code == 200 and r_off.json()["reacted"] is False
        _drain_until(ws_t, "reaction.updated")

        # Regular student s2 (without chat.moderate) CANNOT pin or delete s1's message
        assert (
            client.post(f"/api/class-chat/messages/{root_id}/pin", headers={"cookie": s2c}).status_code == 403
        )
        assert (
            client.delete(f"/api/class-chat/messages/{reply_id}", headers={"cookie": s2c}).status_code == 403
        )

        # Grant chat.moderate + chat.announce to s2 -> s2 CAN pin & delete s1's message
        _owner_exec(
            h,
            "update class_members set permissions = array['chat.moderate', 'chat.announce'] "
            "where class_id = %s and student_id = %s",
            (cls_id, s2_id),
        )
        pin_res = client.post(f"/api/class-chat/messages/{root_id}/pin", headers={"cookie": s2c})
        assert pin_res.status_code == 200 and pin_res.json()["isPinned"] is True
        pin_evt = _drain_until(ws_t, "message.pinned")
        assert pin_evt["isPinned"] is True

        del_mod = client.delete(f"/api/class-chat/messages/{reply_id}", headers={"cookie": s2c})
        assert del_mod.status_code == 200
        del_evt = _drain_until(ws_t, "message.deleted")
        assert del_evt["messageId"] == reply_id

        # Mute channel ("Chỉ giáo viên nhắn"): student cannot toggle mute
        assert (
            client.patch(f"/api/class-chat/channels/{ch_id}/mute", headers={"cookie": s2c}).status_code == 403
        )
        mute_res = client.patch(
            f"/api/class-chat/channels/{ch_id}/mute",
            headers={"cookie": tc},
            json={"muted_for_students": True},
        )
        assert mute_res.status_code == 200 and mute_res.json()["mutedForStudents"] is True
        assert _drain_until(ws_s1, "channel.muted")["mutedForStudents"] is True

        # Regular student s1 blocked on WS send and attachment upload
        ws_s1.send_json(
            {"type": "message.send", "channelId": ch_id, "clientMsgId": str(uuid4()), "body": "Blocked"}
        )
        assert _drain_until(ws_s1, "error")["code"] == "channel_muted"
        up_blocked = client.post(
            f"/api/class-chat/channels/{ch_id}/attachments",
            headers={"cookie": s1c},
            files={"file": ("a.pdf", PDF_BYTES, "application/pdf")},
        )
        assert (up_blocked.status_code, up_blocked.json()) == (403, {"error": "channel_muted"})

        # Teacher AND chat.announce student s2 CAN still send while muted
        ws_t.send_json(
            {"type": "message.send", "channelId": ch_id, "clientMsgId": str(uuid4()), "body": "Teacher OK"}
        )
        assert _drain_until(ws_t, "message.ack")["seq"] > 0
        ws_s2.send_json(
            {"type": "message.send", "channelId": ch_id, "clientMsgId": str(uuid4()), "body": "Announce OK"}
        )
        assert _drain_until(ws_s2, "message.ack")["seq"] > 0


def test_rate_limit_10_per_10s_exam_lock_and_archived_readonly(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock, FakeFileStore]
) -> None:
    client, _, clock, _ = chat_env
    t_id = h.create_user("rl-t@test.local", "teacher")
    h.create_user("rl-se@test.local", "student", t_id)
    h.create_user("rl-sp@test.local", "student", t_id)
    tc = h.login("rl-t@test.local")
    se_cookie = h.login("rl-se@test.local")
    sp_cookie = h.login("rl-sp@test.local")

    test_id = _make_published_test(h, tc)
    exam_cls_id, exam_asg = _assign_and_enroll(h, tc, se_cookie, test_id, "exam")
    prac_cls_id, prac_asg = _assign_and_enroll(h, tc, sp_cookie, test_id, "practice")

    channels = client.get("/api/class-chat/channels", headers={"cookie": tc}).json()["channels"]
    exam_ch_id = next(c["id"] for c in channels if c["classId"] == exam_cls_id)
    prac_ch_id = next(c["id"] for c in channels if c["classId"] == prac_cls_id)

    # 1) Practice attempt allows chat
    prac_res = h.call(sp_cookie, "POST", f"/api/my/assignments/{prac_asg}/attempts", {"device": "desktop"})
    assert prac_res.status == 200
    prac_msgs = client.get(
        f"/api/class-chat/channels/{prac_ch_id}/messages", headers={"cookie": sp_cookie}
    )
    assert prac_msgs.status_code == 200

    # 2) Redis rate limit: 10 messages in 10s succeed, 11th returns rate_limited, after 10.1s succeeds
    with client.websocket_connect(
        f"/api/class-chat/ws?ticket={_ticket(client, sp_cookie)}", headers={"origin": PUBLIC_URL}
    ) as ws_sp:
        ws_sp.receive_json()
        for i in range(10):
            ws_sp.send_json(
                {
                    "type": "message.send",
                    "channelId": prac_ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": f"m{i}",
                }
            )
            _drain_until(ws_sp, "message.ack")

        ws_sp.send_json(
            {"type": "message.send", "channelId": prac_ch_id, "clientMsgId": str(uuid4()), "body": "m11"}
        )
        rl_err = _drain_until(ws_sp, "error")
        assert rl_err["code"] == "rate_limited"

        clock.advance(10.1)
        ws_sp.send_json(
            {"type": "message.send", "channelId": prac_ch_id, "clientMsgId": str(uuid4()), "body": "m12"}
        )
        assert _drain_until(ws_sp, "message.ack")["seq"] == 11

    # 3) Active exam attempt locks ALL chat REST endpoints (403 exam_locked)
    exam_res = h.call(se_cookie, "POST", f"/api/my/assignments/{exam_asg}/attempts", {"device": "desktop"})
    assert exam_res.status == 200
    assert client.get("/api/class-chat/channels", headers={"cookie": se_cookie}).status_code == 403
    assert (
        client.get(
            f"/api/class-chat/channels/{exam_ch_id}/messages", headers={"cookie": se_cookie}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/class-chat/channels/{exam_ch_id}/read",
            headers={"cookie": se_cookie},
            json={"last_read_seq": 1},
        ).status_code
        == 403
    )

    # 4) Archived class: read history allowed, all mutations rejected (409 / class_archived)
    # First seed one message in prac_ch_id (already has 11), grab its id, then archive prac_cls_id
    first_msg_id = client.get(
        f"/api/class-chat/channels/{prac_ch_id}/messages", headers={"cookie": tc}
    ).json()["messages"][0]["id"]
    h.call(tc, "POST", f"/api/classes/{prac_cls_id}/archive")

    arch_ch = next(
        c
        for c in client.get("/api/class-chat/channels", headers={"cookie": tc}).json()["channels"]
        if c["id"] == prac_ch_id
    )
    assert arch_ch["archived"] is True
    assert (
        client.get(f"/api/class-chat/channels/{prac_ch_id}/messages", headers={"cookie": tc}).status_code
        == 200
    )

    assert (
        client.patch(
            f"/api/class-chat/messages/{first_msg_id}", headers={"cookie": sp_cookie}, json={"body": "x"}
        ).status_code
        == 409
    )
    assert (
        client.delete(f"/api/class-chat/messages/{first_msg_id}", headers={"cookie": tc}).status_code == 409
    )
    assert (
        client.post(f"/api/class-chat/messages/{first_msg_id}/pin", headers={"cookie": tc}).status_code == 409
    )
    assert (
        client.post(
            f"/api/class-chat/messages/{first_msg_id}/reactions", headers={"cookie": tc}, json={"emoji": "👍"}
        ).status_code
        == 409
    )
    assert (
        client.patch(f"/api/class-chat/channels/{prac_ch_id}/mute", headers={"cookie": tc}).status_code == 409
    )
    assert (
        client.post(
            f"/api/class-chat/channels/{prac_ch_id}/attachments",
            headers={"cookie": tc},
            files={"file": ("a.pdf", PDF_BYTES, "application/pdf")},
        ).status_code
        == 409
    )

    with client.websocket_connect(
        f"/api/class-chat/ws?ticket={_ticket(client, tc)}", headers={"origin": PUBLIC_URL}
    ) as ws_t:
        ws_t.receive_json()
        ws_t.send_json(
            {"type": "message.send", "channelId": prac_ch_id, "clientMsgId": str(uuid4()), "body": "Archived"}
        )
        assert _drain_until(ws_t, "error")["code"] == "class_archived"


def test_messages_search_and_ws_created_include_sender_avatar_url(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock, FakeFileStore]
) -> None:
    client, _, _, _ = chat_env
    env = _setup_class_with_students(h, "avatar")
    tc, s1c, s2c = env["tc"], env["s1c"], env["s2c"]

    teacher_avatar = "https://lh3.googleusercontent.com/a/chat-teacher=s96-c"
    s1_avatar = "https://lh3.googleusercontent.com/a/chat-s1=s96-c"
    _owner_exec(h, "update users set avatar_url = %s where id = %s", (teacher_avatar, env["teacher_id"]))
    _owner_exec(h, "update users set avatar_url = %s where id = %s", (s1_avatar, env["s1_id"]))

    with (
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={_ticket(client, tc)}", headers={"origin": PUBLIC_URL}
        ) as ws_t,
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={_ticket(client, s1c)}", headers={"origin": PUBLIC_URL}
        ) as ws_s1,
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={_ticket(client, s2c)}", headers={"origin": PUBLIC_URL}
        ) as ws_s2,
    ):
        ch_id = ws_t.receive_json()["channels"][0]["id"]
        ws_s1.receive_json()
        ws_s2.receive_json()

        ws_t.send_json(
            {"type": "message.send", "channelId": ch_id, "clientMsgId": str(uuid4()), "body": "Needle one"}
        )
        _drain_until(ws_t, "message.ack")
        assert _drain_until(ws_t, "message.created")["message"]["senderAvatarUrl"] == teacher_avatar
        assert _drain_until(ws_s1, "message.created")["message"]["senderAvatarUrl"] == teacher_avatar

        ws_s1.send_json(
            {"type": "message.send", "channelId": ch_id, "clientMsgId": str(uuid4()), "body": "Needle two"}
        )
        _drain_until(ws_s1, "message.ack")
        assert _drain_until(ws_t, "message.created")["message"]["senderAvatarUrl"] == s1_avatar

        ws_s2.send_json(
            {"type": "message.send", "channelId": ch_id, "clientMsgId": str(uuid4()), "body": "Needle three"}
        )
        _drain_until(ws_s2, "message.ack")
        assert _drain_until(ws_t, "message.created")["message"]["senderAvatarUrl"] is None

    # GET /messages returns senderAvatarUrl (present and None) for student viewer
    listed = client.get(f"/api/class-chat/channels/{ch_id}/messages", headers={"cookie": s2c})
    assert listed.status_code == 200
    assert [m["senderAvatarUrl"] for m in listed.json()["messages"]] == [teacher_avatar, s1_avatar, None]

    # Search (?q=) also returns senderAvatarUrl
    searched = client.get(f"/api/class-chat/channels/{ch_id}/messages?q=needle", headers={"cookie": s2c})
    assert searched.status_code == 200
    assert [m["senderAvatarUrl"] for m in searched.json()["messages"]] == [teacher_avatar, s1_avatar, None]

