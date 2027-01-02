"""Chat protocol constants, RFC 9562 UUIDv7 generator, body validation, and ChatError."""

import secrets
import threading
import time
from typing import Any
from uuid import UUID

CHAT_EVENTS_CHANNEL = "panxg:chat:events"

ALLOWED_REACTIONS: frozenset[str] = frozenset({"👍", "❤️", "😂", "🙏", "🔥"})
MAX_ATTACHMENTS_PER_MESSAGE = 5
MAX_MESSAGE_BODY_LEN = 4000
RATE_LIMIT_MAX_MESSAGES = 10
RATE_LIMIT_WINDOW_SECONDS = 10
AI_CLASS_RATE_LIMIT = 20
AI_STUDENT_RATE_LIMIT = 5
AI_RATE_LIMIT_WINDOW_SECONDS = 3600
AI_CONTEXT_LIMIT = 15

_uuid7_lock = threading.Lock()
_last_ms = 0
_last_seq = 0


class ChatError(Exception):
    def __init__(self, code: str, status: int = 400, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.status = status
        self.message = message or code


def uuid7(now_ms: int | None = None) -> UUID:
    """Generates a monotonic RFC 9562 UUIDv7 (48-bit Unix ms + version 7 + 12-bit seq + 62-bit rand)."""
    global _last_ms, _last_seq
    ts = now_ms if now_ms is not None else time.time_ns() // 1_000_000
    with _uuid7_lock:
        if ts > _last_ms:
            _last_ms = ts
            _last_seq = secrets.randbits(12)
        else:
            _last_seq = (_last_seq + 1) & 0xFFF
            if _last_seq == 0:
                _last_ms += 1
            ts = _last_ms
        seq = _last_seq
    rand_b = secrets.randbits(62)
    value = ((ts & 0xFFFFFFFFFFFF) << 80) | (0x7 << 76) | (seq << 64) | (0x2 << 62) | rand_b
    return UUID(int=value)


def sanitize_message_body(raw: Any) -> str:
    """Validates plain-text message body (strips null bytes, trims outer whitespace, caps length)."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ChatError("invalid_input", 400)
    cleaned = raw.replace("\x00", "").strip()
    if len(cleaned) > MAX_MESSAGE_BODY_LEN:
        raise ChatError("message_too_long", 400)
    return cleaned
