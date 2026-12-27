"""LLM providers for explanations and the chat: Groq first, Gemini as fallback.

Only question text goes in. Prompts and replies are never logged.
"""

import json
import logging
import os
from collections.abc import Callable
from threading import BoundedSemaphore
from typing import Any

import httpx

from ...shared.infrastructure.gemini import DEFAULT_MODEL as GEMINI_MODEL
from ...shared.infrastructure.gemini import URL as GEMINI_URL
from ...shared.infrastructure.gemini import reply_text
from ..application.ports import Chat, Llm, LlmCut, LlmError

log = logging.getLogger("npa.explain")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
# llama-3.3-70b-versatile is no longer served (404 model_not_found, 2026-12).
GROQ_MODEL = "openai/gpt-oss-120b"
# Room for the thinking of the model and the JSON of a group. Groq stops at 3072 when this is not set (#209).
GROQ_MAX_TOKENS = 8192
# Seconds per provider. A chat request holds a server thread while it waits.
CHAT_TIMEOUT = 20
# Chats waiting for a provider at the same time, both kinds together.
MAX_CHATS = 8


def _post(client: httpx.Client, url: str, headers: dict[str, str], body: Any, timeout: float) -> Any:
    try:
        reply = client.post(url, headers=headers, json=body, timeout=timeout)
    except httpx.HTTPError:
        raise LlmError("provider_error") from None
    if reply.status_code == 429:
        raise LlmError("rate_limited")
    if reply.status_code != 200:
        raise LlmError("provider_error")
    try:
        return reply.json()
    except ValueError:
        raise LlmError("bad_reply") from None


def _groq_text(data: Any) -> tuple[Any, bool]:
    """The text of a reply, and whether the model came to its end."""
    choice = data["choices"][0]
    return choice["message"]["content"], choice.get("finish_reason") in (None, "stop")


def _gemini_text(data: Any) -> tuple[str, bool]:
    return reply_text(data), data["candidates"][0].get("finishReason") in (None, "STOP")


def _object(text: Any, whole: bool) -> dict[str, Any]:
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        raise LlmError("bad_reply") from None
    if not isinstance(parsed, dict):
        raise LlmError("bad_reply")
    if not whole:
        raise LlmCut(parsed)
    return parsed


def groq(api_key: str, client: httpx.Client, model: str = GROQ_MODEL) -> Llm:
    def call(prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        system = f"Reply with one JSON object matching this JSON schema:\n{json.dumps(schema)}"
        body = {
            "model": model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "max_completion_tokens": GROQ_MAX_TOKENS,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        }
        data = _post(client, GROQ_URL, {"Authorization": f"Bearer {api_key}"}, body, 60)
        try:
            text, whole = _groq_text(data)
        except (KeyError, IndexError, TypeError):
            raise LlmError("bad_reply") from None
        return _object(text, whole)

    call.__name__ = "groq"
    return call


def gemini(api_key: str, client: httpx.Client, model: str = GEMINI_MODEL) -> Llm:
    def call(prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
            },
        }
        # The key travels in a header, so it never appears in a logged URL.
        data = _post(client, GEMINI_URL.format(model=model), {"x-goog-api-key": api_key}, body, 120)
        try:
            text, whole = _gemini_text(data)
        except (KeyError, IndexError, TypeError):
            raise LlmError("bad_reply") from None
        return _object(text, whole)

    call.__name__ = "gemini"
    return call


def _text(text: Any, whole: bool) -> str:
    """A cut reply is refused: half an explanation can mislead, and the student cannot see that it is half."""
    if not whole or not isinstance(text, str) or not text.strip():
        raise LlmError("bad_reply")
    return text.strip()


def groq_chat(api_key: str, client: httpx.Client, model: str = GROQ_MODEL) -> Chat:
    def call(system: str, messages: list[dict[str, str]]) -> str:
        body = {
            "model": model,
            "temperature": 0.5,
            "messages": [{"role": "system", "content": system}, *messages],
        }
        data = _post(client, GROQ_URL, {"Authorization": f"Bearer {api_key}"}, body, CHAT_TIMEOUT)
        try:
            return _text(*_groq_text(data))
        except (KeyError, IndexError, TypeError):
            raise LlmError("bad_reply") from None

    call.__name__ = "groq"
    return call


def gemini_chat(api_key: str, client: httpx.Client, model: str = GEMINI_MODEL) -> Chat:
    def call(system: str, messages: list[dict[str, str]]) -> str:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [
                {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages
            ],
            "generationConfig": {"temperature": 0.5},
        }
        data = _post(client, GEMINI_URL.format(model=model), {"x-goog-api-key": api_key}, body, CHAT_TIMEOUT)
        try:
            return _text(*_gemini_text(data))
        except (KeyError, IndexError, TypeError):
            raise LlmError("bad_reply") from None

    call.__name__ = "gemini"
    return call


def at_most(chat: Chat, limit: int) -> Chat:
    """Refuses a call at once while `limit` others wait, so that chats never take every server thread."""
    places = BoundedSemaphore(limit)

    def call(system: str, messages: list[dict[str, str]]) -> str:
        if not places.acquire(blocking=False):
            raise LlmError("rate_limited")
        try:
            return chat(system, messages)
        finally:
            places.release()

    return call


def with_fallback[T](*providers: Callable[..., T]) -> Callable[..., T]:
    def call(*args: Any) -> T:
        error = LlmError("provider_error")
        for provider in providers:
            try:
                return provider(*args)
            except LlmCut:
                raise  # part of it is good: the caller asks only for the rest
            except LlmError as e:
                log.warning("llm provider %s failed: %s", getattr(provider, "__name__", "?"), e.code)
                error = e
        raise error

    return call


def from_env(client: httpx.Client) -> Llm:
    fallback = gemini(os.environ["GEMINI_API_KEY"], client, os.environ.get("GEMINI_MODEL") or GEMINI_MODEL)
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        return fallback
    return with_fallback(groq(key, client, os.environ.get("GROQ_MODEL") or GROQ_MODEL), fallback)


def chat_from_env(client: httpx.Client) -> Chat | None:
    """None when neither key is set: the chat route then answers 503."""
    providers: list[Chat] = []
    if key := os.environ.get("GROQ_API_KEY"):
        providers.append(groq_chat(key, client, os.environ.get("GROQ_MODEL") or GROQ_MODEL))
    if key := os.environ.get("GEMINI_API_KEY"):
        providers.append(gemini_chat(key, client, os.environ.get("GEMINI_MODEL") or GEMINI_MODEL))
    return with_fallback(*providers) if providers else None
