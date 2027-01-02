"""TDD tests for the dedicated async chat service (npa_chat): health, WS ticket, CSWSH,
presence TTL, typing Pub/Sub, exam_started 4403 close, practice, member_removed & class_archived (#383).
"""

import json
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_chat_api_events import _assign_and_enroll, _make_published_test

from conftest import Harness
from npa_api.shared.infrastructure.events import CONTROL_CHANNEL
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


@pytest.fixture
def chat_env(h: Harness) -> Iterator[tuple[TestClient, InMemoryChatRedis, FakeClock]]:
    clock = FakeClock(h.now)
    redis = InMemoryChatRedis(monotonic=clock.monotonic)
    pool = open_async_pool(url_for(h.db.name, "npa_app"), max_size=5, open_immediately=False)
    app = build_chat_app(pool=pool, redis=redis, public_url=PUBLIC_URL, now=clock.now)
    with TestClient(app) as client:
        yield client, redis, clock


def _issue_ticket(client: TestClient, cookie: str, origin: str = PUBLIC_URL) -> Any:
    return client.post(
        "/api/class-chat/ws-ticket",
        headers={"cookie": cookie, "origin": origin},
    )


def test_health_reports_ok_and_degraded_when_redis_fails(
    chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock],
) -> None:
    client, redis, _ = chat_env
    res = client.get("/api/class-chat/health")
    assert (res.status_code, res.json()) == (200, {"status": "ok"})

    redis.healthy = False
    degraded = client.get("/api/class-chat/health")
    assert degraded.status_code == 503
    assert degraded.json()["status"] == "degraded"


def test_ws_ticket_single_use_expiry_and_origin_enforcement(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock]
) -> None:
    client, _, clock = chat_env
    h.create_user("ws-t@test.local", "teacher")
    cookie = h.login("ws-t@test.local")

    # Unauthenticated rejected
    assert client.post("/api/class-chat/ws-ticket", headers={"origin": PUBLIC_URL}).status_code == 401
    # Wrong or missing Origin rejected
    assert _issue_ticket(client, cookie, origin="https://evil.example").status_code == 403
    assert client.post("/api/class-chat/ws-ticket", headers={"cookie": cookie}).status_code == 403

    # Valid ticket issued
    t_res = _issue_ticket(client, cookie)
    assert t_res.status_code == 200
    ticket = t_res.json()["ticket"]
    assert t_res.json()["expiresIn"] == 30

    # Wrong Origin on WS rejected before accept
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={ticket}", headers={"origin": "https://evil.example"}
        ):
            pass

    # Missing ticket rejected before accept
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/class-chat/ws", headers={"origin": PUBLIC_URL}):
            pass

    # Valid Origin + valid ticket connects
    with client.websocket_connect(
        f"/api/class-chat/ws?ticket={ticket}", headers={"origin": PUBLIC_URL}
    ) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "connected"

    # Reusing the same ticket a second time is rejected (single-use GETDEL)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={ticket}", headers={"origin": PUBLIC_URL}
        ):
            pass

    # Expired ticket (> 30s) is rejected before accept
    t2 = _issue_ticket(client, cookie).json()["ticket"]
    clock.advance(31)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={t2}", headers={"origin": PUBLIC_URL}
        ):
            pass


def test_heartbeat_presence_ttl_and_typing_pubsub_without_postgres_writes(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock]
) -> None:
    client, _, clock = chat_env
    t_id = h.create_user("pres-t@test.local", "teacher")
    s_id = h.create_user("pres-s@test.local", "student", t_id)
    tc = h.login("pres-t@test.local")
    sc = h.login("pres-s@test.local")

    cls_id: str = h.call(tc, "POST", "/api/classes", {"name": "Presence Class"}).json["id"]
    code: str = h.call(tc, "POST", f"/api/classes/{cls_id}/invites", {"expiresInDays": 7}).json["code"]
    h.call(sc, "POST", f"/api/invites/{code}/join")

    t_ticket = _issue_ticket(client, tc).json()["ticket"]
    s_ticket = _issue_ticket(client, sc).json()["ticket"]

    with (
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={t_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws_t,
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={s_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws_s,
    ):
        t_hello = ws_t.receive_json()
        ws_s.receive_json()
        channel_id = t_hello["channels"][0]["id"]

        # Both online right after connect
        pres = client.get(f"/api/class-chat/classes/{cls_id}/presence", headers={"cookie": tc})
        assert pres.status_code == 200
        assert set(pres.json()["onlineUserIds"]) == {str(t_id), str(s_id)}

        # Advance 35s: teacher sends heartbeat ping, student does not
        clock.advance(35)
        ws_t.send_json({"type": "ping"})
        assert ws_t.receive_json() == {"type": "pong"}

        # Advance another 30s (65s since student's last heartbeat, 30s since teacher's)
        clock.advance(30)
        pres2 = client.get(f"/api/class-chat/classes/{cls_id}/presence", headers={"cookie": tc})
        assert pres2.json()["onlineUserIds"] == [str(t_id)]

        # Typing event relays via Redis Pub/Sub to channel members and writes 0 rows to Postgres
        ws_t.send_json({"type": "typing", "channelId": channel_id, "isTyping": True})
        evt = ws_s.receive_json()
        assert evt == {
            "type": "typing",
            "channelId": channel_id,
            "userId": str(t_id),
            "isTyping": True,
        }
        assert h.owner_rows("select count(*) as n from messages")[0]["n"] == 0


def test_exam_mode_locks_ticket_and_closes_active_ws_with_4403_while_practice_is_allowed(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock]
) -> None:
    client, redis, _ = chat_env
    t_id = h.create_user("ac-t@test.local", "teacher")
    s_exam = h.create_user("ac-se@test.local", "student", t_id)
    h.create_user("ac-sp@test.local", "student", t_id)
    tc = h.login("ac-t@test.local")
    se_cookie = h.login("ac-se@test.local")
    sp_cookie = h.login("ac-sp@test.local")

    test_id = _make_published_test(h, tc)
    _, exam_asg = _assign_and_enroll(h, tc, se_cookie, test_id, "exam")
    _, prac_asg = _assign_and_enroll(h, tc, sp_cookie, test_id, "practice")

    # Student starts PRACTICE attempt -> ticket and WS are NOT locked
    r_prac = h.call(sp_cookie, "POST", f"/api/my/assignments/{prac_asg}/attempts", {"device": "desktop"})
    assert r_prac.status == 200
    p_ticket = _issue_ticket(client, sp_cookie)
    assert p_ticket.status_code == 200
    with client.websocket_connect(
        f"/api/class-chat/ws?ticket={p_ticket.json()['ticket']}", headers={"origin": PUBLIC_URL}
    ) as ws_p:
        assert ws_p.receive_json()["type"] == "connected"

    # Student gets a ticket BEFORE starting exam, connects WS, then exam_started arrives -> closed with 4403
    live_ticket = _issue_ticket(client, se_cookie).json()["ticket"]
    pre_ticket = _issue_ticket(client, se_cookie).json()["ticket"]
    with client.websocket_connect(
        f"/api/class-chat/ws?ticket={live_ticket}", headers={"origin": PUBLIC_URL}
    ) as ws_live:
        assert ws_live.receive_json()["type"] == "connected"
        # Start exam attempt in another tab
        att = h.call(se_cookie, "POST", f"/api/my/assignments/{exam_asg}/attempts", {"device": "desktop"})
        assert att.status == 200
        # Simulate api publishing exam_started over Redis Pub/Sub
        redis.publish_sync(
            CONTROL_CHANNEL,
            json.dumps({"type": "exam_started", "user_id": str(s_exam), "attempt_id": att.json["attemptId"]}),
        )
        with pytest.raises(WebSocketDisconnect) as exc:
            ws_live.receive_json()
        assert exc.value.code == 4403

    # New ws-ticket while exam is active -> 403 exam_locked
    blocked = _issue_ticket(client, se_cookie)
    assert (blocked.status_code, blocked.json()) == (403, {"error": "exam_locked"})

    # Opening WS with pre-issued ticket while exam is active -> closed with 4403
    with client.websocket_connect(
        f"/api/class-chat/ws?ticket={pre_ticket}", headers={"origin": PUBLIC_URL}
    ) as ws_pre:
        with pytest.raises(WebSocketDisconnect) as exc2:
            ws_pre.receive_json()
        assert exc2.value.code == 4403


def test_member_removed_and_class_archived_control_events(
    h: Harness, chat_env: tuple[TestClient, InMemoryChatRedis, FakeClock]
) -> None:
    client, redis, _ = chat_env
    t_id = h.create_user("ctrl-t@test.local", "teacher")
    s_id = h.create_user("ctrl-s@test.local", "student", t_id)
    tc = h.login("ctrl-t@test.local")
    sc = h.login("ctrl-s@test.local")

    cls_id: str = h.call(tc, "POST", "/api/classes", {"name": "Ctrl Class"}).json["id"]
    code: str = h.call(tc, "POST", f"/api/classes/{cls_id}/invites", {"expiresInDays": 7}).json["code"]
    h.call(sc, "POST", f"/api/invites/{code}/join")

    t_ticket = _issue_ticket(client, tc).json()["ticket"]
    s_ticket = _issue_ticket(client, sc).json()["ticket"]

    with (
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={t_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws_t,
        client.websocket_connect(
            f"/api/class-chat/ws?ticket={s_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws_s,
    ):
        t_hello = ws_t.receive_json()
        ws_s.receive_json()
        channel_id = t_hello["channels"][0]["id"]

        # Remove student -> chat drops student's channel subscription and notifies
        redis.publish_sync(
            CONTROL_CHANNEL,
            json.dumps({"type": "member_removed", "class_id": cls_id, "user_id": str(s_id)}),
        )
        removed_evt = ws_s.receive_json()
        assert removed_evt == {
            "type": "channel_removed",
            "classId": cls_id,
            "channelIds": [channel_id],
        }

        # Archive class -> teacher receives read-only signal; removed student does NOT
        redis.publish_sync(
            CONTROL_CHANNEL,
            json.dumps({"type": "class_archived", "class_id": cls_id}),
        )
        archived_evt = ws_t.receive_json()
        assert archived_evt == {"type": "class_archived", "classId": cls_id, "readOnly": True}
        # Confirm student's WS is still alive (ping -> pong) and did NOT get archived_evt
        ws_s.send_json({"type": "ping"})
        assert ws_s.receive_json() == {"type": "pong"}
