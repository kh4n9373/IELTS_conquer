"""TDD tests for @AI streaming assistant in Class Chat (#385).

Covers:
- Dedicated env toggle (`AI_CLASS_CHAT` / `CLASS_AI_CHAT_ENABLED`) independent of `AI_EXPLANATIONS`/`AI_CHAT`
- Trigger detection (`@AI`, `@PANXG` case-insensitive word boundary, `ask_ai: true`; non-triggers ignored)
- Async Gemini SSE parser via `httpx.MockTransport` (skips `thought: true` parts, never leaks API key)
- Full WS lifecycle: user message saved immediately, `ai.thinking`, `ai.chunk` streaming,
  single atomic Postgres row (`sender_kind = 'ai'`, `sender_id = NULL`, `seq`), `message.created`
- Context cap: max 15 non-deleted messages from that channel only (no tests/questions/answer keys)
- Redis hourly rate limits: 5/hour/student, 20/hour/class (teachers count toward class quota)
- Error recovery: provider 5xx/timeout/mid-stream failure emits `ai.error`, saves nothing, chat stays healthy
- Security guards: active exam attempt (+ grace), archived class, muted channel blocked before calling Gemini
"""

from collections.abc import AsyncIterator, Iterator
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from test_chat_api_events import _assign_and_enroll, _make_published_test
from test_chat_realtime import FakeClock, FakeFileStore, _drain_until, _setup_class_with_students, _ticket

from conftest import Harness
from npa_api.testing import url_for
from npa_chat.ai import (
    ChatContextMessage,
    ClassAiError,
    GeminiClassAiStreamer,
    class_ai_streamer_from_env,
    is_class_ai_enabled,
    should_trigger_ai,
)
from npa_chat.app import build_chat_app
from npa_chat.db import open_async_pool
from npa_chat.hub import EXAM_LOCKED_CLOSE_CODE
from npa_chat.redis_client import InMemoryChatRedis

PUBLIC_URL = "https://panxg.test"


class FakeAiStreamer:
    """Deterministic async streamer for WS integration tests (zero live network calls)."""

    def __init__(
        self,
        chunks: list[str] | None = None,
        *,
        fail_with: Exception | None = None,
        fail_after_chunks: int | None = None,
    ) -> None:
        self.chunks = chunks if chunks is not None else ["Xin chào ", "cả lớp!"]
        self.fail_with = fail_with
        self.fail_after_chunks = fail_after_chunks
        self.calls: list[list[ChatContextMessage]] = []

    async def stream(self, messages: list[ChatContextMessage]) -> AsyncIterator[str]:
        self.calls.append(list(messages))
        if self.fail_with is not None and self.fail_after_chunks is None:
            raise self.fail_with
        for idx, chunk in enumerate(self.chunks):
            yield chunk
            if self.fail_with is not None and self.fail_after_chunks == idx + 1:
                raise self.fail_with


def _make_chat_client(
    h: Harness,
    *,
    ai_streamer: Any = None,
    ai_enabled: bool = True,
) -> Iterator[tuple[TestClient, InMemoryChatRedis, FakeClock]]:
    clock = FakeClock(h.now)
    redis = InMemoryChatRedis(monotonic=clock.monotonic)
    store = FakeFileStore()
    pool = open_async_pool(url_for(h.db.name, "npa_app"), max_size=5, open_immediately=False)
    app = build_chat_app(
        pool=pool,
        redis=redis,
        public_url=PUBLIC_URL,
        now=clock.now,
        store=store,
        ai_streamer=ai_streamer if ai_enabled else None,
    )
    with TestClient(app) as client:
        yield client, redis, clock


def _owner_query(h: Harness, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    with h.db.owner_pool.connection() as conn:
        return list(conn.execute(sql, params).fetchall())


# --- Unit tests: Env toggle, Trigger detection, Gemini SSE parser ---


def test_env_toggle_is_independent_of_other_ai_switches() -> None:
    # Off by default even when AI_EXPLANATIONS, AI_CHAT, AI_REVIEW_CHAT, and GEMINI_API_KEY are set
    env_other_on = {
        "GEMINI_API_KEY": "secret-key",
        "AI_EXPLANATIONS": "1",
        "AI_CHAT": "1",
        "AI_REVIEW_CHAT": "1",
    }
    assert is_class_ai_enabled(env_other_on) is False
    assert class_ai_streamer_from_env(env_other_on) is None

    # Off when enabled flag is set without GEMINI_API_KEY
    assert is_class_ai_enabled({"AI_CLASS_CHAT": "1"}) is True
    assert class_ai_streamer_from_env({"AI_CLASS_CHAT": "1"}) is None
    assert class_ai_streamer_from_env({"CLASS_AI_CHAT_ENABLED": "true"}) is None

    # Enabled via AI_CLASS_CHAT=1 or CLASS_AI_CHAT_ENABLED=true with GEMINI_API_KEY
    for flag in ({"AI_CLASS_CHAT": "1"}, {"CLASS_AI_CHAT_ENABLED": "true"}, {"CLASS_AI_CHAT_ENABLED": "1"}):
        streamer = class_ai_streamer_from_env({**flag, "GEMINI_API_KEY": "test-key"})
        assert isinstance(streamer, GeminiClassAiStreamer)


@pytest.mark.parametrize(
    ("body", "ask_ai", "expected"),
    [
        ("@AI giúp mình câu này", False, True),
        ("nhờ @ai giải thích", False, True),
        ("Chào @PANXG!", False, True),
        ("(@panxg) ơi", False, True),
        ("Tin nhắn bình thường", True, True),
        ("Tin nhắn bình thường", False, False),
        ("Email mình là student@ai.com nhé", False, False),
        ("Trang @panxger không phải tag", False, False),
        ("Học @airflow mỗi ngày", False, False),
    ],
)
def test_trigger_detection(body: str, ask_ai: bool, expected: bool) -> None:
    assert should_trigger_ai(body, ask_ai=ask_ai) is expected


@pytest.mark.anyio
async def test_gemini_sse_streamer_skips_thought_parts_and_uses_header_key() -> None:
    captured_requests: list[httpx.Request] = []
    sse_payload = (
        'data: {"candidates":[{"content":{"parts":'
        '[{"text":"Internal reasoning","thought":true}]}}]}\n\n'
        'data: {"candidates":[{"content":{"parts":'
        '[{"text":"Internal 2","thought":true},{"text":"Câu trả lời "}]}}]}\n\n'
        'data: {"candidates":[{"content":{"parts":[{"text":"ngắn gọn."}]}}]}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse_payload.encode()
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        streamer = GeminiClassAiStreamer(
            api_key="super-secret-gemini-key",
            model="gemini-3.5-flash-lite",
            client=http_client,
        )
        msg = ChatContextMessage(sender_kind="user", sender_name="An", sender_role="student", body="@AI")
        chunks = [delta async for delta in streamer.stream([msg])]

    assert chunks == ["Câu trả lời ", "ngắn gọn."]
    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert "streamGenerateContent" in str(req.url)
    assert "alt=sse" in str(req.url)
    assert "super-secret-gemini-key" not in str(req.url)
    assert req.headers.get("x-goog-api-key") == "super-secret-gemini-key"


@pytest.mark.anyio
async def test_gemini_sse_streamer_maps_5xx_and_timeout_without_leaking_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream overloaded")

    msg = ChatContextMessage(sender_kind="user", sender_name="An", sender_role="student", body="@AI hi")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_500)) as http_client:
        streamer = GeminiClassAiStreamer(api_key="leak-check-secret-999", client=http_client)
        with pytest.raises(ClassAiError) as exc_info:
            async for _ in streamer.stream([msg]):
                pass
        assert exc_info.value.code == "ai_provider_error"
    assert "leak-check-secret-999" not in caplog.text

    def handler_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_timeout)) as http_client:
        streamer = GeminiClassAiStreamer(api_key="leak-check-secret-999", client=http_client)
        with pytest.raises(ClassAiError) as exc_info:
            async for _ in streamer.stream([msg]):
                pass
        assert exc_info.value.code == "ai_timeout"
    assert "leak-check-secret-999" not in caplog.text


# --- Integration tests: WS lifecycle, context cap, rate limits, error recovery, guards ---


def test_ai_disabled_notifies_caller_without_calling_gemini(h: Harness) -> None:
    env = _setup_class_with_students(h, "ai-off")
    fake = FakeAiStreamer()
    for client, _redis, _clock in _make_chat_client(h, ai_streamer=fake, ai_enabled=False):
        s1_ticket = _ticket(client, env["s1c"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={s1_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws:
            connected = ws.receive_json()
            ch_id = connected["channels"][0]["id"]
            ws.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "@AI giải thích giúp mình",
                }
            )
            ack = _drain_until(ws, "message.ack")
            assert ack["seq"] == 1
            err = _drain_until(ws, "ai.error")
            assert err["code"] == "ai_disabled"
            assert err["channelId"] == ch_id
            assert fake.calls == []


def test_normal_message_does_not_trigger_ai(h: Harness) -> None:
    env = _setup_class_with_students(h, "ai-normal")
    fake = FakeAiStreamer()
    for client, _redis, _clock in _make_chat_client(h, ai_streamer=fake, ai_enabled=True):
        s1_ticket = _ticket(client, env["s1c"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={s1_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws:
            ch_id = ws.receive_json()["channels"][0]["id"]
            ws.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "Chào mọi người, hôm nay học bài nào?",
                }
            )
            _drain_until(ws, "message.created")
            assert fake.calls == []


def test_ai_streaming_lifecycle_persists_single_ai_row_with_seq(h: Harness) -> None:
    env = _setup_class_with_students(h, "ai-stream")
    fake = FakeAiStreamer(chunks=["Thì hiện tại hoàn thành ", "diễn tả hành động bắt đầu ở quá khứ."])
    for client, _redis, _clock in _make_chat_client(h, ai_streamer=fake, ai_enabled=True):
        s1_ticket = _ticket(client, env["s1c"])
        t_ticket = _ticket(client, env["tc"])
        with (
            client.websocket_connect(
                f"/api/class-chat/ws?ticket={s1_ticket}", headers={"origin": PUBLIC_URL}
            ) as ws_s1,
            client.websocket_connect(
                f"/api/class-chat/ws?ticket={t_ticket}", headers={"origin": PUBLIC_URL}
            ) as ws_t,
        ):
            ch_id = ws_s1.receive_json()["channels"][0]["id"]
            ws_t.receive_json()

            ws_s1.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "@AI phân biệt hiện tại hoàn thành giúp mình",
                }
            )
            ack = _drain_until(ws_s1, "message.ack")
            user_msg_id = ack["messageId"]

            # Teacher receives: user message.created -> ai.thinking -> ai.chunk(s) -> AI message.created
            events: list[dict[str, Any]] = []
            for _ in range(15):
                ev = ws_t.receive_json()
                events.append(ev)
                if ev.get("type") == "message.created" and ev.get("message", {}).get("senderKind") == "ai":
                    break

            types = [e["type"] for e in events]
            assert "ai.thinking" in types
            assert "ai.chunk" in types
            thinking = next(e for e in events if e["type"] == "ai.thinking")
            stream_id = thinking["streamId"]
            assert thinking["replyToId"] == user_msg_id

            chunks = [e["delta"] for e in events if e["type"] == "ai.chunk" and e["streamId"] == stream_id]
            assert chunks == ["Thì hiện tại hoàn thành ", "diễn tả hành động bắt đầu ở quá khứ."]

            ai_created = events[-1]
            assert ai_created["type"] == "message.created"
            assert ai_created["streamId"] == stream_id
            ai_msg = ai_created["message"]
            assert ai_msg["senderKind"] == "ai"
            assert ai_msg["senderId"] is None
            assert ai_msg["senderRole"] == "ai"
            assert ai_msg["senderAvatarUrl"] is None
            assert ai_msg["replyToId"] == user_msg_id
            assert ai_msg["seq"] == 2
            assert ai_msg["body"] == "Thì hiện tại hoàn thành diễn tả hành động bắt đầu ở quá khứ."

            # Verify exactly 1 AI row persisted in Postgres
            rows = _owner_query(
                h,
                """select sender_id, sender_kind, seq, body, reply_to_id
                   from messages where channel_id = %s order by seq asc""",
                (UUID(ch_id),),
            )
            assert len(rows) == 2
            assert rows[1]["sender_id"] is None
            assert rows[1]["sender_kind"] == "ai"
            assert rows[1]["seq"] == 2
            assert str(rows[1]["reply_to_id"]) == user_msg_id


def test_ask_ai_flag_triggers_ai_without_mention(h: Harness) -> None:
    env = _setup_class_with_students(h, "ai-flag")
    fake = FakeAiStreamer(chunks=["Đã nhận câu hỏi!"])
    for client, _redis, _clock in _make_chat_client(h, ai_streamer=fake, ai_enabled=True):
        s1_ticket = _ticket(client, env["s1c"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={s1_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws:
            ch_id = ws.receive_json()["channels"][0]["id"]
            ws.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "Giải thích câu điều kiện loại 2",
                    "ask_ai": True,
                }
            )
            ai_created = None
            for _ in range(15):
                ev = ws.receive_json()
                if ev.get("type") == "message.created" and ev.get("message", {}).get("senderKind") == "ai":
                    ai_created = ev
                    break
            assert ai_created is not None
            assert ai_created["message"]["body"] == "Đã nhận câu hỏi!"
            assert len(fake.calls) == 1


def test_ai_context_capped_to_last_15_non_deleted_messages_only(h: Harness) -> None:
    env = _setup_class_with_students(h, "ai-ctx")
    fake = FakeAiStreamer(chunks=["Tóm tắt xong."])
    for client, _redis, clock in _make_chat_client(h, ai_streamer=fake, ai_enabled=True):
        t_ticket = _ticket(client, env["tc"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={t_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws:
            ch_id = ws.receive_json()["channels"][0]["id"]
            # Send 20 normal messages; soft-delete message #18 so it must be excluded from context
            msg_ids: list[str] = []
            for i in range(1, 21):
                if i % 8 == 0:
                    clock.advance(11)
                ws.send_json(
                    {
                        "type": "message.send",
                        "channelId": ch_id,
                        "clientMsgId": str(uuid4()),
                        "body": f"Tin nhắn số {i}",
                    }
                )
                ack = _drain_until(ws, "message.ack")
                _drain_until(ws, "message.created")
                msg_ids.append(ack["messageId"])

            # Delete message #18
            del_res = client.delete(f"/api/class-chat/messages/{msg_ids[17]}", headers={"cookie": env["tc"]})
            assert del_res.status_code == 200
            _drain_until(ws, "message.deleted")

            # Now send #21 triggering @PANXG
            clock.advance(11)
            ws.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "@PANXG tóm tắt giúp thầy",
                }
            )
            for _ in range(15):
                ev = ws.receive_json()
                is_ai = (
                    ev.get("type") == "message.created"
                    and ev.get("message", {}).get("senderKind") == "ai"
                )
                if is_ai:
                    break

            assert len(fake.calls) == 1
            ctx = fake.calls[0]
            assert len(ctx) == 15
            bodies = [m.body for m in ctx]
            assert "Tin nhắn số 18" not in bodies
            assert "Tin nhắn số 1" not in bodies
            assert bodies[-1] == "@PANXG tóm tắt giúp thầy"


def test_ai_rate_limits_5_per_student_and_20_per_class_per_hour(h: Harness) -> None:
    env = _setup_class_with_students(h, "ai-rl")
    fake = FakeAiStreamer(chunks=["OK"])
    for client, _redis, clock in _make_chat_client(h, ai_streamer=fake, ai_enabled=True):
        s1_ticket = _ticket(client, env["s1c"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={s1_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws_s1:
            ch_id = ws_s1.receive_json()["channels"][0]["id"]

            # Student 1 calls @AI 5 times -> all 5 succeed
            for i in range(5):
                ws_s1.send_json(
                    {
                        "type": "message.send",
                        "channelId": ch_id,
                        "clientMsgId": str(uuid4()),
                        "body": f"@AI câu hỏi {i}",
                    }
                )
                for _ in range(15):
                    ev = ws_s1.receive_json()
                    is_ai = (
                        ev.get("type") == "message.created"
                        and ev.get("message", {}).get("senderKind") == "ai"
                    )
                    if is_ai:
                        break
            assert len(fake.calls) == 5

            # 6th call by Student 1 -> rejected with ai_rate_limited, Gemini NOT called
            ws_s1.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "@AI câu hỏi thứ 6",
                }
            )
            err = _drain_until(ws_s1, "ai.error")
            assert err["code"] == "ai_rate_limited"
            assert len(fake.calls) == 5

        t_ticket = _ticket(client, env["tc"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={t_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws_t:
            ws_t.receive_json()

            # Teacher is not capped at 5/h, so teacher can use remaining 15 calls (class total = 20)
            for i in range(15):
                if i % 8 == 0:
                    clock.advance(11)
                ws_t.send_json(
                    {
                        "type": "message.send",
                        "channelId": ch_id,
                        "clientMsgId": str(uuid4()),
                        "body": f"@AI teacher q {i}",
                    }
                )
                for _ in range(15):
                    ev = ws_t.receive_json()
                    is_ai = (
                        ev.get("type") == "message.created"
                        and ev.get("message", {}).get("senderKind") == "ai"
                    )
                    if is_ai:
                        break
            assert len(fake.calls) == 20

            # 21st call in the class (even by teacher) -> rejected with ai_rate_limited
            clock.advance(11)
            ws_t.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "@AI câu thứ 21",
                }
            )
            class_err = _drain_until(ws_t, "ai.error")
            assert class_err["code"] == "ai_rate_limited"
            assert len(fake.calls) == 20


def test_ai_mid_stream_error_emits_ai_error_and_saves_nothing(h: Harness) -> None:
    env = _setup_class_with_students(h, "ai-err")
    fake = FakeAiStreamer(
        chunks=["Đoạn đầu bị đứt..."],
        fail_with=ClassAiError("ai_provider_error"),
        fail_after_chunks=1,
    )
    for client, _redis, _clock in _make_chat_client(h, ai_streamer=fake, ai_enabled=True):
        s1_ticket = _ticket(client, env["s1c"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={s1_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws:
            ch_id = ws.receive_json()["channels"][0]["id"]
            ws.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "@AI hãy trả lời",
                }
            )
            _drain_until(ws, "ai.thinking")
            _drain_until(ws, "ai.chunk")
            err = _drain_until(ws, "ai.error")
            assert err["code"] == "ai_provider_error"
            assert err["channelId"] == ch_id

            # Verify NO AI message saved in Postgres
            rows = _owner_query(
                h,
                "select sender_kind from messages where channel_id = %s",
                (UUID(ch_id),),
            )
            assert [r["sender_kind"] for r in rows] == ["user"]

            # Normal messages still work after AI failure
            ws.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "Chat thường vẫn chạy tốt",
                }
            )
            created = _drain_until(ws, "message.created")
            assert created["message"]["body"] == "Chat thường vẫn chạy tốt"
            assert created["message"]["seq"] == 2


def test_ai_blocked_during_exam_attempt_and_archived_class_and_muted_channel(h: Harness) -> None:
    env = _setup_class_with_students(h, "ai-guard")
    fake = FakeAiStreamer(chunks=["Không bao giờ chạy"])

    # 1) Muted channel blocks student @AI before calling Gemini
    for client, _redis, _clock in _make_chat_client(h, ai_streamer=fake, ai_enabled=True):
        ch_res = client.get("/api/class-chat/channels", headers={"cookie": env["tc"]})
        ch_id = ch_res.json()["channels"][0]["id"]
        mute_res = client.patch(
            f"/api/class-chat/channels/{ch_id}/mute",
            json={"mutedForStudents": True},
            headers={"cookie": env["tc"]},
        )
        assert mute_res.status_code == 200

        s1_ticket = _ticket(client, env["s1c"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={s1_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws:
            ws.receive_json()
            ws.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "@AI giúp em với",
                }
            )
            err = _drain_until(ws, "error")
            assert err["code"] == "channel_muted"
            assert fake.calls == []

        # Unmute for exam test
        client.patch(
            f"/api/class-chat/channels/{ch_id}/mute",
            json={"mutedForStudents": False},
            headers={"cookie": env["tc"]},
        )

        # 2) Active exam attempt blocks student @AI and closes WS with 4403
        test_id = _make_published_test(h, env["tc"])
        _, assignment_id = _assign_and_enroll(h, env["tc"], env["s1c"], test_id, "exam")
        s1_ticket2 = _ticket(client, env["s1c"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={s1_ticket2}", headers={"origin": PUBLIC_URL}
        ) as ws:
            ws.receive_json()
            # Start exam attempt after WS connected
            start_res = h.call(
                env["s1c"], "POST", f"/api/my/assignments/{assignment_id}/attempts", {"device": "desktop"}
            )
            assert start_res.status == 200, start_res.json
            ws.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "@AI đáp án câu 1 là gì?",
                }
            )
            with pytest.raises(Exception) as close_exc:
                ws.receive_json()
            assert getattr(close_exc.value, "code", None) == EXAM_LOCKED_CLOSE_CODE
            assert fake.calls == []

        # 3) Archived class blocks teacher @AI before calling Gemini
        arch = h.call(env["tc"], "POST", f"/api/classes/{env['class_id']}/archive", {})
        assert arch.status == 204
        t_ticket = _ticket(client, env["tc"])
        with client.websocket_connect(
            f"/api/class-chat/ws?ticket={t_ticket}", headers={"origin": PUBLIC_URL}
        ) as ws:
            ws.receive_json()
            ws.send_json(
                {
                    "type": "message.send",
                    "channelId": ch_id,
                    "clientMsgId": str(uuid4()),
                    "body": "@AI tổng kết lớp",
                }
            )
            err = _drain_until(ws, "error")
            assert err["code"] == "class_archived"
            assert fake.calls == []
