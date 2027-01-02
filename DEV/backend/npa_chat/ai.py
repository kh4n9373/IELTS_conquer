"""Async Gemini SSE streaming client and trigger/env helpers for Class Chat @AI (#385)."""

import json
import logging
import os
import re
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from npa_api.shared.infrastructure.gemini import DEFAULT_MODEL as GEMINI_DEFAULT_MODEL

log = logging.getLogger("npa.chat.ai")

GEMINI_STREAM_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"
)
AI_MENTION_RE = re.compile(r"(?i)(?<!\w)@(?:ai|panxg)(?!\w)")

CLASS_AI_SYSTEM_PROMPT = (
    "Bạn là Trợ lý AI của lớp học tiếng Anh PANXG English. "
    "Hãy trả lời ngắn gọn, dễ hiểu, thân thiện và đúng trọng tâm câu hỏi của giáo viên hoặc học viên. "
    "Không bao giờ bịa đặt đề thi hay bảng đáp án."
)


@dataclass(frozen=True)
class ChatContextMessage:
    sender_kind: str  # 'user' | 'ai'
    sender_name: str
    sender_role: str  # 'teacher' | 'student' | 'ai'
    body: str


class ClassAiError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ClassAiStreamer(Protocol):
    def stream(self, messages: list[ChatContextMessage]) -> AsyncIterator[str]: ...


def should_trigger_ai(body: str, *, ask_ai: bool = False) -> bool:
    """True when explicitly flagged (`ask_ai`) or text contains `@AI` / `@PANXG` on word boundaries."""
    return bool(ask_ai) or bool(AI_MENTION_RE.search(body or ""))


def _is_truthy_flag(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true")


def is_class_ai_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Dedicated toggle for Class Chat AI, independent of AI_EXPLANATIONS / AI_CHAT / AI_REVIEW_CHAT."""
    source = os.environ if env is None else env
    return _is_truthy_flag(source.get("AI_CLASS_CHAT")) or _is_truthy_flag(
        source.get("CLASS_AI_CHAT_ENABLED")
    )


def _build_gemini_contents(messages: list[ChatContextMessage]) -> list[dict[str, Any]]:
    contents: list[dict[str, Any]] = []
    for msg in messages:
        role = "model" if msg.sender_kind == "ai" else "user"
        text = msg.body if role == "model" else f"{msg.sender_name}: {msg.body}"
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"][0]["text"] += f"\n{text}"
        else:
            contents.append({"role": role, "parts": [{"text": text}]})
    if not contents:
        contents.append({"role": "user", "parts": [{"text": "Xin chào"}]})
    return contents


def _extract_sse_deltas(payload: Any) -> list[str]:
    """Extracts user-facing text deltas from a Gemini SSE JSON chunk, strictly skipping thought parts."""
    if not isinstance(payload, dict):
        return []
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return []
    first = candidates[0]
    if not isinstance(first, dict):
        return []
    content = first.get("content")
    if not isinstance(content, dict):
        return []
    parts = content.get("parts")
    if not isinstance(parts, list):
        return []
    out: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("thought"):
            continue
        text = part.get("text")
        if isinstance(text, str) and text:
            out.append(text)
    return out


class GeminiClassAiStreamer:
    """Async Gemini SSE streamer using `httpx.AsyncClient` and header-based API key."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = GEMINI_DEFAULT_MODEL,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model.strip() or GEMINI_DEFAULT_MODEL
        self._external_client = client

    async def stream(self, messages: list[ChatContextMessage]) -> AsyncIterator[str]:
        url = GEMINI_STREAM_URL.format(model=self._model)
        headers = {"x-goog-api-key": self._api_key}
        body = {
            "systemInstruction": {"parts": [{"text": CLASS_AI_SYSTEM_PROMPT}]},
            "contents": _build_gemini_contents(messages),
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 1024},
        }
        timeout = httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)
        client = self._external_client or httpx.AsyncClient(follow_redirects=False, timeout=timeout)
        close_after = self._external_client is None
        try:
            async with client.stream("POST", url, headers=headers, json=body) as response:
                if response.status_code != 200:
                    log.warning(
                        "Gemini class chat stream failed: status=%d model=%s",
                        response.status_code,
                        self._model,
                    )
                    code = "ai_rate_limited" if response.status_code == 429 else "ai_provider_error"
                    raise ClassAiError(code)
                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        log.warning("Gemini class chat stream returned invalid JSON: model=%s", self._model)
                        raise ClassAiError("ai_provider_error") from None
                    for delta in _extract_sse_deltas(chunk):
                        yield delta
        except ClassAiError:
            raise
        except httpx.TimeoutException:
            log.warning("Gemini class chat stream timed out: model=%s", self._model)
            raise ClassAiError("ai_timeout") from None
        except httpx.HTTPError as err:
            log.warning(
                "Gemini class chat stream HTTP error: type=%s model=%s",
                type(err).__name__,
                self._model,
            )
            raise ClassAiError("ai_provider_error") from None
        finally:
            if close_after:
                await client.aclose()


def class_ai_streamer_from_env(
    env: Mapping[str, str] | None = None,
) -> GeminiClassAiStreamer | None:
    """Returns a configured Gemini streamer only when Class Chat AI is enabled and GEMINI_API_KEY is set."""
    source = os.environ if env is None else env
    if not is_class_ai_enabled(source):
        return None
    api_key = source.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    model = source.get("GEMINI_MODEL", "").strip() or GEMINI_DEFAULT_MODEL
    return GeminiClassAiStreamer(api_key=api_key, model=model)
