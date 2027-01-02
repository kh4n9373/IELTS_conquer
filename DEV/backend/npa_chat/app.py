"""FastAPI async application for the dedicated `chat` container (`/api/class-chat/*`)."""

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from npa_api.shared.api.http import SESSION_COOKIE
from npa_api.shared.application.files import FileStore
from npa_api.shared.domain.clock import Clock
from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure.events import CONTROL_CHANNEL

from .ai import ClassAiError, ClassAiStreamer, should_trigger_ai
from .db import (
    AsyncPool,
    async_session_identity,
    class_member_ids_async,
    has_open_exam_attempt_async,
    is_pg_ready,
    user_channels_async,
)
from .hub import EXAM_LOCKED_CLOSE_CODE, TYPING_CHANNEL, ClientConnection, ConnectionHub
from .protocol import (
    AI_CLASS_RATE_LIMIT,
    AI_CONTEXT_LIMIT,
    AI_RATE_LIMIT_WINDOW_SECONDS,
    AI_STUDENT_RATE_LIMIT,
    CHAT_EVENTS_CHANNEL,
    RATE_LIMIT_MAX_MESSAGES,
    RATE_LIMIT_WINDOW_SECONDS,
    ChatError,
    uuid7,
)
from .redis_client import ChatRedis
from .repo import (
    check_channel_can_upload,
    create_ai_message,
    create_message,
    delete_message,
    edit_message,
    fetch_ai_context_messages,
    list_messages,
    list_user_channels,
    mark_channel_read,
    toggle_channel_mute,
    toggle_pin_message,
    toggle_reaction,
    upload_chat_attachments,
)
from .uploads import stream_chat_attachments

log = logging.getLogger("npa.chat")

WS_TICKET_TTL_SECONDS = 30
PRESENCE_TTL_SECONDS = 60
TICKET_PREFIX = "panxg:ws_ticket:"
PRESENCE_PREFIX = "panxg:presence:"
RATE_LIMIT_PREFIX = "panxg:chat:rl:"


def _normalize_origin(value: str | None) -> str:
    return (value or "").strip().rstrip("/")


def _origin_matches(origin: str | None, public_url: str) -> bool:
    expected = _normalize_origin(public_url)
    return bool(expected) and _normalize_origin(origin) == expected


def _presence_key(user_id: UUID | str) -> str:
    return f"{PRESENCE_PREFIX}{user_id}"


def _ticket_key(ticket: str) -> str:
    return f"{TICKET_PREFIX}{ticket}"


def _rate_limit_key(user_id: UUID | str) -> str:
    return f"{RATE_LIMIT_PREFIX}{user_id}"


def _ai_class_rate_limit_key(class_id: UUID | str) -> str:
    return f"rl:ai:class:{class_id}"


def _ai_user_rate_limit_key(user_id: UUID | str) -> str:
    return f"rl:ai:user:{user_id}"


def _require_uuid(raw: Any) -> UUID:
    if raw is None or raw == "":
        raise ChatError("invalid_input", 400)
    try:
        return UUID(str(raw))
    except ValueError:
        raise ChatError("invalid_input", 400) from None


def _optional_uuid(raw: Any) -> UUID | None:
    if raw is None or raw == "":
        return None
    return _require_uuid(raw)


def _parse_uuid_list(raw: Any) -> list[UUID]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ChatError("invalid_input", 400)
    return [_require_uuid(item) for item in raw]


async def _read_json_dict(request: Request, *, allow_empty: bool = False) -> dict[str, Any]:
    raw = await request.body()
    if not raw.strip():
        if allow_empty:
            return {}
        raise ChatError("invalid_input", 400)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise ChatError("invalid_input", 400) from None
    if not isinstance(parsed, dict):
        raise ChatError("invalid_input", 400)
    return parsed


def build_chat_app(
    *,
    pool: AsyncPool,
    redis: ChatRedis,
    public_url: str,
    now: Clock | None = None,
    store: FileStore | None = None,
    ai_streamer: ClassAiStreamer | None = None,
) -> FastAPI:
    clock = now or (lambda: datetime.now(UTC))
    hub = ConnectionHub()
    background_tasks: set[asyncio.Task[None]] = set()

    async def _require_identity(request: Request) -> Identity:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            raise ChatError("unauthenticated", 401)
        identity = await async_session_identity(pool, token, clock())
        if identity is None:
            raise ChatError("unauthenticated", 401)
        if await has_open_exam_attempt_async(pool, identity, clock()):
            raise ChatError("exam_locked", 403)
        return identity

    async def _publish_chat_event(event: dict[str, Any]) -> None:
        await redis.publish(CHAT_EVENTS_CHANNEL, json.dumps(event))

    async def _run_ai_stream(
        identity: Identity,
        channel_uuid: UUID,
        trigger_msg_uuid: UUID,
        stream_id: str,
    ) -> None:
        channel_id_str = str(channel_uuid)
        trigger_id_str = str(trigger_msg_uuid)
        if ai_streamer is None:
            return
        await _publish_chat_event(
            {
                "type": "ai.thinking",
                "channelId": channel_id_str,
                "streamId": stream_id,
                "replyToId": trigger_id_str,
            }
        )
        try:
            context = await fetch_ai_context_messages(
                pool, identity, channel_uuid, limit=AI_CONTEXT_LIMIT
            )
            parts: list[str] = []
            async for delta in ai_streamer.stream(context):
                if not delta:
                    continue
                parts.append(delta)
                await _publish_chat_event(
                    {
                        "type": "ai.chunk",
                        "channelId": channel_id_str,
                        "streamId": stream_id,
                        "delta": delta,
                    }
                )
            full_text = "".join(parts).strip()
            if not full_text:
                raise ClassAiError("ai_empty_reply")
            ai_message = await create_ai_message(
                pool,
                identity,
                channel_id=channel_uuid,
                body=full_text,
                reply_to_id=trigger_msg_uuid,
            )
            await _publish_chat_event(
                {
                    "type": "message.created",
                    "channelId": channel_id_str,
                    "streamId": stream_id,
                    "message": ai_message,
                }
            )
        except asyncio.CancelledError:
            raise
        except ClassAiError as err:
            await _publish_chat_event(
                {
                    "type": "ai.error",
                    "channelId": channel_id_str,
                    "streamId": stream_id,
                    "replyToId": trigger_id_str,
                    "code": err.code,
                }
            )
        except ChatError as err:
            await _publish_chat_event(
                {
                    "type": "ai.error",
                    "channelId": channel_id_str,
                    "streamId": stream_id,
                    "replyToId": trigger_id_str,
                    "code": err.code,
                }
            )
        except Exception as err:
            log.warning("Class AI background stream failed (%s)", type(err).__name__)
            await _publish_chat_event(
                {
                    "type": "ai.error",
                    "channelId": channel_id_str,
                    "streamId": stream_id,
                    "replyToId": trigger_id_str,
                    "code": "ai_provider_error",
                }
            )

    def _spawn_ai_stream(
        identity: Identity,
        channel_uuid: UUID,
        trigger_msg_uuid: UUID,
    ) -> None:
        stream_id = str(uuid7())
        task = asyncio.create_task(
            _run_ai_stream(identity, channel_uuid, trigger_msg_uuid, stream_id)
        )
        background_tasks.add(task)

        def _done(t: asyncio.Task[None]) -> None:
            background_tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:
                log.warning("Unhandled AI stream task error (%s)", type(t.exception()).__name__)

        task.add_done_callback(_done)

    async def _redis_listener() -> None:
        while True:
            try:
                async for channel, raw in redis.subscribe(
                    CONTROL_CHANNEL, TYPING_CHANNEL, CHAT_EVENTS_CHANNEL
                ):
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    if channel == CONTROL_CHANNEL:
                        await hub.handle_control_event(event)
                    elif channel == TYPING_CHANNEL:
                        await hub.handle_typing_event(event)
                    elif channel == CHAT_EVENTS_CHANNEL:
                        await hub.handle_chat_event(event)
            except asyncio.CancelledError:
                raise
            except Exception as err:
                log.warning("Redis Pub/Sub listener error (%s); retrying", type(err).__name__)
                await asyncio.sleep(1.0)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await pool.open()
        listener = asyncio.create_task(_redis_listener())
        try:
            yield
        finally:
            for task in list(background_tasks):
                task.cancel()
            for task in list(background_tasks):
                with suppress(asyncio.CancelledError):
                    await task
            listener.cancel()
            with suppress(asyncio.CancelledError):
                await listener
            await redis.aclose()
            await pool.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.hub = hub

    @app.exception_handler(ChatError)
    async def _handle_chat_error(_: Request, exc: ChatError) -> JSONResponse:
        return JSONResponse({"error": exc.code}, status_code=exc.status)

    @app.get("/api/class-chat/health")
    async def health() -> JSONResponse:
        pg_ok = await is_pg_ready(pool)
        redis_ok = await redis.ping()
        if pg_ok and redis_ok:
            return JSONResponse({"status": "ok"}, status_code=200)
        return JSONResponse({"status": "degraded"}, status_code=503)

    @app.post("/api/class-chat/ws-ticket")
    async def issue_ws_ticket(request: Request) -> JSONResponse:
        if not _origin_matches(request.headers.get("origin"), public_url):
            return JSONResponse({"error": "invalid_origin"}, status_code=403)
        identity = await _require_identity(request)

        ticket = secrets.token_urlsafe(32)
        payload = json.dumps(
            {
                "user_id": str(identity.user_id),
                "role": identity.role,
                "teacher_id": str(identity.teacher_id) if identity.teacher_id else None,
            }
        )
        await redis.set_ex(_ticket_key(ticket), payload, WS_TICKET_TTL_SECONDS)
        return JSONResponse({"ticket": ticket, "expiresIn": WS_TICKET_TTL_SECONDS}, status_code=200)

    @app.get("/api/class-chat/classes/{class_id}/presence")
    async def class_presence(class_id: UUID, request: Request) -> JSONResponse:
        identity = await _require_identity(request)
        member_ids = await class_member_ids_async(pool, identity, class_id)
        if member_ids is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        online: list[str] = []
        for uid in member_ids:
            if await redis.exists(_presence_key(uid)):
                online.append(str(uid))
        return JSONResponse({"onlineUserIds": online}, status_code=200)

    @app.get("/api/class-chat/channels")
    async def get_channels(request: Request) -> JSONResponse:
        identity = await _require_identity(request)
        channels = await list_user_channels(pool, identity)
        return JSONResponse({"channels": channels}, status_code=200)

    @app.get("/api/class-chat/channels/{channel_id}/messages")
    async def get_channel_messages(
        channel_id: UUID,
        request: Request,
        before_seq: int | None = Query(default=None, ge=1),
        after_seq: int | None = Query(default=None, ge=0),
        limit: int = Query(default=50, ge=1, le=100),
        q: str | None = Query(default=None),
    ) -> JSONResponse:
        identity = await _require_identity(request)
        data = await list_messages(
            pool,
            identity,
            channel_id,
            before_seq=before_seq,
            after_seq=after_seq,
            limit=limit,
            query=q,
        )
        return JSONResponse(data, status_code=200)

    @app.post("/api/class-chat/channels/{channel_id}/read")
    async def post_channel_read(channel_id: UUID, request: Request) -> JSONResponse:
        identity = await _require_identity(request)
        body = await _read_json_dict(request)
        raw_seq = body.get("last_read_seq", body.get("lastReadSeq"))
        if not isinstance(raw_seq, int) or isinstance(raw_seq, bool):
            raise ChatError("invalid_input", 400)
        result = await mark_channel_read(pool, identity, channel_id, raw_seq)
        return JSONResponse(result, status_code=200)

    @app.post("/api/class-chat/channels/{channel_id}/attachments")
    async def post_channel_attachments(channel_id: UUID, request: Request) -> JSONResponse:
        identity = await _require_identity(request)
        await check_channel_can_upload(pool, identity, channel_id)
        temp_files = await stream_chat_attachments(request)
        try:
            items = await upload_chat_attachments(
                pool, identity, channel_id=channel_id, files=temp_files, store=store
            )
        finally:
            for path, _ in temp_files:
                path.unlink(missing_ok=True)
        payload: dict[str, Any] = {"attachments": items}
        if len(items) == 1:
            payload.update(items[0])
        return JSONResponse(payload, status_code=201)

    @app.patch("/api/class-chat/messages/{message_id}")
    async def patch_message(message_id: UUID, request: Request) -> JSONResponse:
        identity = await _require_identity(request)
        body = await _read_json_dict(request)
        updated = await edit_message(pool, identity, message_id, body.get("body"))
        await _publish_chat_event(
            {"type": "message.updated", "channelId": updated["channelId"], "message": updated}
        )
        return JSONResponse(updated, status_code=200)

    @app.delete("/api/class-chat/messages/{message_id}")
    async def remove_message(message_id: UUID, request: Request) -> JSONResponse:
        identity = await _require_identity(request)
        deleted = await delete_message(pool, identity, message_id, store)
        await _publish_chat_event(
            {
                "type": "message.deleted",
                "channelId": deleted["channelId"],
                "messageId": deleted["id"],
                "deletedAt": deleted["deletedAt"],
            }
        )
        return JSONResponse(deleted, status_code=200)

    @app.post("/api/class-chat/messages/{message_id}/pin")
    async def pin_message(message_id: UUID, request: Request) -> JSONResponse:
        identity = await _require_identity(request)
        result = await toggle_pin_message(pool, identity, message_id)
        await _publish_chat_event(
            {
                "type": "message.pinned",
                "channelId": result["channelId"],
                "messageId": result["id"],
                "isPinned": result["isPinned"],
            }
        )
        return JSONResponse(result, status_code=200)

    @app.post("/api/class-chat/messages/{message_id}/reactions")
    async def react_message(message_id: UUID, request: Request) -> JSONResponse:
        identity = await _require_identity(request)
        body = await _read_json_dict(request)
        emoji = body.get("emoji")
        if not isinstance(emoji, str):
            raise ChatError("invalid_emoji", 400)
        result = await toggle_reaction(pool, identity, message_id, emoji)
        await _publish_chat_event({"type": "reaction.updated", **result})
        return JSONResponse(result, status_code=200)

    @app.patch("/api/class-chat/channels/{channel_id}/mute")
    async def mute_channel(channel_id: UUID, request: Request) -> JSONResponse:
        identity = await _require_identity(request)
        body = await _read_json_dict(request, allow_empty=True)
        raw_muted = body.get("muted_for_students", body.get("mutedForStudents"))
        muted: bool | None = None
        if raw_muted is not None:
            if not isinstance(raw_muted, bool):
                raise ChatError("invalid_input", 400)
            muted = raw_muted
        result = await toggle_channel_mute(pool, identity, channel_id, muted)
        await _publish_chat_event({"type": "channel.muted", **result})
        return JSONResponse(result, status_code=200)

    @app.websocket("/api/class-chat/ws")
    async def chat_ws(websocket: WebSocket) -> None:
        # Strict CSWSH check and single-use ticket consumption BEFORE accept().
        if not _origin_matches(websocket.headers.get("origin"), public_url):
            await websocket.close(code=1008)
            return
        ticket = websocket.query_params.get("ticket", "").strip()
        if not ticket:
            await websocket.close(code=1008)
            return
        raw = await redis.getdel(_ticket_key(ticket))
        if raw is None:
            await websocket.close(code=1008)
            return
        try:
            data = json.loads(raw)
            identity = Identity(
                user_id=UUID(data["user_id"]),
                role=data["role"],
                teacher_id=UUID(data["teacher_id"]) if data.get("teacher_id") else None,
            )
        except Exception:
            await websocket.close(code=1008)
            return

        # Anti-cheat: if student entered an exam after receiving the ticket, close with 4403.
        if await has_open_exam_attempt_async(pool, identity, clock()):
            await websocket.accept()
            await websocket.close(code=EXAM_LOCKED_CLOSE_CODE, reason="exam_in_progress")
            return

        channels = await user_channels_async(pool, identity)
        conn = ClientConnection(
            websocket=websocket,
            identity=identity,
            channels={ch["id"]: ch["classId"] for ch in channels},
        )
        await websocket.accept()
        hub.register(conn)
        await redis.set_ex(_presence_key(identity.user_id), "1", PRESENCE_TTL_SECONDS)

        try:
            await websocket.send_json(
                {
                    "type": "connected",
                    "userId": str(identity.user_id),
                    "channels": channels,
                }
            )
            while True:
                msg = await websocket.receive_json()
                if not isinstance(msg, dict):
                    continue
                kind = msg.get("type")
                if kind == "ping":
                    await redis.set_ex(_presence_key(identity.user_id), "1", PRESENCE_TTL_SECONDS)
                    await websocket.send_json({"type": "pong"})
                elif kind in ("typing", "typing.start", "typing.stop"):
                    ch_id = str(msg.get("channelId", msg.get("channel_id", "")))
                    is_typing = (
                        bool(msg.get("isTyping", False)) if kind == "typing" else (kind == "typing.start")
                    )
                    if ch_id in conn.channels:
                        await redis.publish(
                            TYPING_CHANNEL,
                            json.dumps(
                                {
                                    "channelId": ch_id,
                                    "userId": str(identity.user_id),
                                    "isTyping": is_typing,
                                }
                            ),
                        )
                elif kind == "message.send":
                    if await has_open_exam_attempt_async(pool, identity, clock()):
                        await websocket.close(code=EXAM_LOCKED_CLOSE_CODE, reason="exam_in_progress")
                        return

                    raw_client_id = msg.get("clientMsgId", msg.get("client_msg_id"))
                    client_id_str = str(raw_client_id) if raw_client_id is not None else None
                    allowed = await redis.check_rate_limit(
                        _rate_limit_key(identity.user_id),
                        RATE_LIMIT_MAX_MESSAGES,
                        RATE_LIMIT_WINDOW_SECONDS,
                    )
                    if not allowed:
                        await websocket.send_json(
                            {
                                "type": "error",
                                "code": "rate_limited",
                                "clientMsgId": client_id_str,
                                "message": "rate_limited",
                            }
                        )
                        continue
                    try:
                        channel_uuid = _require_uuid(msg.get("channelId", msg.get("channel_id")))
                        client_uuid = _require_uuid(raw_client_id)
                        reply_uuid = _optional_uuid(msg.get("replyToId", msg.get("reply_to_id")))
                        att_ids = _parse_uuid_list(
                            msg.get("attachmentIds", msg.get("attachment_ids"))
                        )
                        created, is_dup = await create_message(
                            pool,
                            identity,
                            channel_id=channel_uuid,
                            client_msg_id=client_uuid,
                            raw_body=msg.get("body"),
                            reply_to_id=reply_uuid,
                            attachment_ids=att_ids,
                        )
                    except ChatError as err:
                        await websocket.send_json(
                            {
                                "type": "error",
                                "code": err.code,
                                "clientMsgId": client_id_str,
                                "message": err.message,
                            }
                        )
                        continue

                    await websocket.send_json(
                        {
                            "type": "message.ack",
                            "clientMsgId": str(client_uuid),
                            "messageId": created["id"],
                            "channelId": created["channelId"],
                            "seq": created["seq"],
                        }
                    )
                    if not is_dup:
                        await _publish_chat_event(
                            {
                                "type": "message.created",
                                "channelId": created["channelId"],
                                "message": created,
                            }
                        )
                        ask_ai = bool(msg.get("askAi", msg.get("ask_ai", False)))
                        if should_trigger_ai(created["body"], ask_ai=ask_ai):
                            if ai_streamer is None:
                                await websocket.send_json(
                                    {
                                        "type": "ai.error",
                                        "channelId": created["channelId"],
                                        "replyToId": created["id"],
                                        "code": "ai_disabled",
                                        "message": "Trợ lý AI trong chat lớp đang tắt.",
                                    }
                                )
                            else:
                                class_id_str = conn.channels.get(str(created["channelId"])) or str(
                                    created["channelId"]
                                )
                                student_ok = True
                                if identity.role == "student":
                                    student_ok = await redis.check_rate_limit(
                                        _ai_user_rate_limit_key(identity.user_id),
                                        AI_STUDENT_RATE_LIMIT,
                                        AI_RATE_LIMIT_WINDOW_SECONDS,
                                    )
                                class_ok = (
                                    await redis.check_rate_limit(
                                        _ai_class_rate_limit_key(class_id_str),
                                        AI_CLASS_RATE_LIMIT,
                                        AI_RATE_LIMIT_WINDOW_SECONDS,
                                    )
                                    if student_ok
                                    else False
                                )
                                if not (student_ok and class_ok):
                                    await websocket.send_json(
                                        {
                                            "type": "ai.error",
                                            "channelId": created["channelId"],
                                            "replyToId": created["id"],
                                            "code": "ai_rate_limited",
                                            "message": "Đã đạt giới hạn lượt hỏi AI trong giờ này.",
                                        }
                                    )
                                else:
                                    _spawn_ai_stream(identity, channel_uuid, UUID(created["id"]))
        except WebSocketDisconnect:
            pass
        finally:
            hub.unregister(conn)

    return app
