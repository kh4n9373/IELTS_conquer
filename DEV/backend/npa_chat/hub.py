"""In-process WebSocket connection hub for routing typing and control events."""

import logging
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket

from npa_api.shared.domain.identity import Identity

log = logging.getLogger("npa.chat.hub")

TYPING_CHANNEL = "panxg:chat:typing"
EXAM_LOCKED_CLOSE_CODE = 4403


@dataclass(eq=False)
class ClientConnection:
    websocket: WebSocket
    identity: Identity
    # channel_id (str) -> class_id (str)
    channels: dict[str, str] = field(default_factory=dict)

    @property
    def user_id_str(self) -> str:
        return str(self.identity.user_id)

    async def send_json_safe(self, payload: dict[str, Any]) -> None:
        with suppress(Exception):
            await self.websocket.send_json(payload)


class ConnectionHub:
    def __init__(self) -> None:
        self._by_user: dict[str, set[ClientConnection]] = {}
        self._by_channel: dict[str, set[ClientConnection]] = {}
        self._by_class: dict[str, set[ClientConnection]] = {}

    def register(self, conn: ClientConnection) -> None:
        self._by_user.setdefault(conn.user_id_str, set()).add(conn)
        for ch_id, cls_id in conn.channels.items():
            self._by_channel.setdefault(ch_id, set()).add(conn)
            self._by_class.setdefault(cls_id, set()).add(conn)

    def unregister(self, conn: ClientConnection) -> None:
        users = self._by_user.get(conn.user_id_str)
        if users:
            users.discard(conn)
            if not users:
                del self._by_user[conn.user_id_str]
        for ch_id, cls_id in list(conn.channels.items()):
            self._discard_from(self._by_channel, ch_id, conn)
            self._discard_from(self._by_class, cls_id, conn)

    @staticmethod
    def _discard_from(mapping: dict[str, set[ClientConnection]], key: str, conn: ClientConnection) -> None:
        bucket = mapping.get(key)
        if bucket:
            bucket.discard(conn)
            if not bucket:
                del mapping[key]

    async def handle_control_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "exam_started":
            user_id = str(event.get("user_id", ""))
            for conn in list(self._by_user.get(user_id, ())):
                self.unregister(conn)
                with suppress(Exception):
                    await conn.websocket.close(code=EXAM_LOCKED_CLOSE_CODE, reason="exam_in_progress")
        elif kind == "member_removed":
            user_id = str(event.get("user_id", ""))
            class_id = str(event.get("class_id", ""))
            for conn in list(self._by_user.get(user_id, ())):
                removed_ch = [ch for ch, cid in conn.channels.items() if cid == class_id]
                if not removed_ch:
                    continue
                for ch_id in removed_ch:
                    conn.channels.pop(ch_id, None)
                    self._discard_from(self._by_channel, ch_id, conn)
                self._discard_from(self._by_class, class_id, conn)
                await conn.send_json_safe(
                    {"type": "channel_removed", "classId": class_id, "channelIds": removed_ch}
                )
        elif kind == "class_archived":
            class_id = str(event.get("class_id", ""))
            payload = {"type": "class_archived", "classId": class_id, "readOnly": True}
            for conn in list(self._by_class.get(class_id, ())):
                await conn.send_json_safe(payload)

    async def handle_typing_event(self, event: dict[str, Any]) -> None:
        channel_id = str(event.get("channelId", ""))
        sender_id = str(event.get("userId", ""))
        payload = {
            "type": "typing",
            "channelId": channel_id,
            "userId": sender_id,
            "isTyping": bool(event.get("isTyping", False)),
        }
        for conn in list(self._by_channel.get(channel_id, ())):
            if conn.user_id_str != sender_id:
                await conn.send_json_safe(payload)

    async def handle_chat_event(self, event: dict[str, Any]) -> None:
        channel_id = str(event.get("channelId", ""))
        if not channel_id:
            return
        for conn in list(self._by_channel.get(channel_id, ())):
            await conn.send_json_safe(event)
