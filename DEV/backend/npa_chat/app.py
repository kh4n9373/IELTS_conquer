"""FastAPI async application for the dedicated `chat` container (`/api/class-chat/*`)."""

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from uuid import UUID

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from npa_api.shared.api.http import SESSION_COOKIE
from npa_api.shared.domain.clock import Clock
from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure.events import CONTROL_CHANNEL

from .db import (
    AsyncPool,
    async_session_identity,
    class_member_ids_async,
    has_open_exam_attempt_async,
    is_pg_ready,
    user_channels_async,
)
from .hub import EXAM_LOCKED_CLOSE_CODE, TYPING_CHANNEL, ClientConnection, ConnectionHub
from .redis_client import ChatRedis

log = logging.getLogger("npa.chat")

WS_TICKET_TTL_SECONDS = 30
PRESENCE_TTL_SECONDS = 60
TICKET_PREFIX = "panxg:ws_ticket:"
PRESENCE_PREFIX = "panxg:presence:"


def _normalize_origin(value: str | None) -> str:
    return (value or "").strip().rstrip("/")


def _origin_matches(origin: str | None, public_url: str) -> bool:
    expected = _normalize_origin(public_url)
    return bool(expected) and _normalize_origin(origin) == expected


def _presence_key(user_id: UUID | str) -> str:
    return f"{PRESENCE_PREFIX}{user_id}"


def _ticket_key(ticket: str) -> str:
    return f"{TICKET_PREFIX}{ticket}"


def build_chat_app(
    *,
    pool: AsyncPool,
    redis: ChatRedis,
    public_url: str,
    now: Clock | None = None,
) -> FastAPI:
    clock = now or (lambda: datetime.now(UTC))
    hub = ConnectionHub()

    async def _redis_listener() -> None:
        while True:
            try:
                async for channel, raw in redis.subscribe(CONTROL_CHANNEL, TYPING_CHANNEL):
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
            listener.cancel()
            with suppress(asyncio.CancelledError):
                await listener
            await redis.aclose()
            await pool.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.hub = hub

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
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return JSONResponse({"error": "unauthenticated"}, status_code=401)
        identity = await async_session_identity(pool, token, clock())
        if identity is None:
            return JSONResponse({"error": "unauthenticated"}, status_code=401)
        if await has_open_exam_attempt_async(pool, identity, clock()):
            return JSONResponse({"error": "exam_locked"}, status_code=403)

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
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return JSONResponse({"error": "unauthenticated"}, status_code=401)
        identity = await async_session_identity(pool, token, clock())
        if identity is None:
            return JSONResponse({"error": "unauthenticated"}, status_code=401)
        if await has_open_exam_attempt_async(pool, identity, clock()):
            return JSONResponse({"error": "exam_locked"}, status_code=403)
        member_ids = await class_member_ids_async(pool, identity, class_id)
        if member_ids is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        online: list[str] = []
        for uid in member_ids:
            if await redis.exists(_presence_key(uid)):
                online.append(str(uid))
        return JSONResponse({"onlineUserIds": online}, status_code=200)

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
                elif kind == "typing":
                    channel_id = str(msg.get("channelId", ""))
                    if channel_id in conn.channels:
                        await redis.publish(
                            TYPING_CHANNEL,
                            json.dumps(
                                {
                                    "channelId": channel_id,
                                    "userId": str(identity.user_id),
                                    "isTyping": bool(msg.get("isTyping", False)),
                                }
                            ),
                        )
        except WebSocketDisconnect:
            pass
        finally:
            hub.unregister(conn)

    return app
