import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from npa_api.tutoring.application.ports import LlmCut, LlmError
from npa_api.tutoring.infrastructure import llm
from npa_api.tutoring.infrastructure.llm import from_env, groq, with_fallback

SCHEMA: dict[str, Any] = {"type": "object"}


def client(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def groq_reply(content: str, status: int = 200) -> Callable[[httpx.Request], httpx.Response]:
    return lambda req: httpx.Response(status, json={"choices": [{"message": {"content": content}}]})


def test_groq_parses_json_content() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return groq_reply('{"items":[]}')(req)

    assert groq("k", client(handler))("p", SCHEMA) == {"items": []}
    assert seen[0].headers["authorization"] == "Bearer k"
    assert json.loads(seen[0].content)["response_format"] == {"type": "json_object"}


def test_groq_429_is_rate_limited() -> None:
    with pytest.raises(LlmError) as err:
        groq("k", client(groq_reply("", 429)))("p", SCHEMA)
    assert err.value.code == "rate_limited"


def test_invalid_json_is_bad_reply() -> None:
    with pytest.raises(LlmError) as err:
        groq("k", client(groq_reply("not json")))("p", SCHEMA)
    assert err.value.code == "bad_reply"


def test_timeout_is_provider_error() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=req)

    with pytest.raises(LlmError) as err:
        groq("k", client(handler))("p", SCHEMA)
    assert err.value.code == "provider_error"


def test_fallback_uses_second_on_error() -> None:
    def first(prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        raise LlmError("rate_limited")

    assert with_fallback(first, lambda p, s: {"ok": 1})("p", SCHEMA) == {"ok": 1}


def test_fallback_raises_last_error() -> None:
    def fail(code: str) -> Any:
        def provider(prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
            raise LlmError(code)  # type: ignore[arg-type]

        return provider

    with pytest.raises(LlmError) as err:
        with_fallback(fail("rate_limited"), fail("quota_exceeded"))("p", SCHEMA)
    assert err.value.code == "quota_exceeded"


def test_from_env_without_groq_uses_gemini_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    hosts: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        hosts.append(req.url.host)
        body = {"candidates": [{"content": {"parts": [{"text": '{"a":1}'}]}}]}
        return httpx.Response(200, json=body)

    assert from_env(client(handler))("p", SCHEMA) == {"a": 1}
    assert hosts == ["generativelanguage.googleapis.com"]
    assert llm.GROQ_URL.startswith("https://api.groq.com/")


HISTORY = [
    {"role": "user", "content": "Hi"},
    {"role": "assistant", "content": "Hello"},
    {"role": "user", "content": "Help"},
]


def test_groq_chat_sends_system_and_history_and_returns_text() -> None:
    seen: list[Any] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return groq_reply("Sure.")(req)

    assert llm.groq_chat("k", client(handler))("sys", HISTORY) == "Sure."
    assert seen[0]["messages"] == [{"role": "system", "content": "sys"}, *HISTORY]
    assert "response_format" not in seen[0]


def test_gemini_chat_maps_assistant_to_model() -> None:
    seen: list[Any] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "Ok."}]}}]})

    assert llm.gemini_chat("g", client(handler))("sys", HISTORY) == "Ok."
    assert seen[0]["systemInstruction"] == {"parts": [{"text": "sys"}]}
    assert [c["role"] for c in seen[0]["contents"]] == ["user", "model", "user"]
    assert seen[0]["contents"][1]["parts"] == [{"text": "Hello"}]


def answers(groq: tuple[str, str], gemini: tuple[str, str], asked: list[str]) -> httpx.Client:
    """Both providers: the text of each and why it stopped there."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.groq.com":
            asked.append("groq")
            choice = {"message": {"content": groq[0]}, "finish_reason": groq[1]}
            return httpx.Response(200, json={"choices": [choice]})
        asked.append("gemini")
        candidate = {"content": {"parts": [{"text": gemini[0]}]}, "finishReason": gemini[1]}
        return httpx.Response(200, json={"candidates": [candidate]})

    return client(handler)


@pytest.fixture
def both_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setenv("GEMINI_API_KEY", "g")


@pytest.mark.parametrize("reason", ["length", "content_filter"])
def test_a_chat_reply_that_stopped_midway_goes_to_the_other_provider(both_keys: None, reason: str) -> None:
    asked: list[str] = []
    chat = llm.chat_from_env(answers(("Vì đoạn B nói rằng", reason), ("Trọn câu.", "STOP"), asked))
    assert chat is not None
    assert (chat("sys", HISTORY), asked) == ("Trọn câu.", ["groq", "gemini"])


@pytest.mark.parametrize("reason", ["MAX_TOKENS", "SAFETY"])
def test_a_chat_reply_that_both_providers_cut_is_an_error(both_keys: None, reason: str) -> None:
    chat = llm.chat_from_env(answers(("Vì đoạn", "length"), ("Vì đoạn", reason), []))
    assert chat is not None
    with pytest.raises(LlmError, match="bad_reply"):
        chat("sys", HISTORY)


def test_a_whole_reply_of_either_provider_is_taken() -> None:
    http = answers(('{"a":1}', "stop"), ('{"a":2}', "STOP"), [])
    assert [groq("k", http)("p", SCHEMA), llm.gemini("g", http)("p", SCHEMA)] == [{"a": 1}, {"a": 2}]


def test_a_cut_explanation_reply_says_so_and_keeps_what_came() -> None:
    http = answers(('{"items":[1]}', "length"), ('{"items":[2]}', "MAX_TOKENS"), [])
    for provider, came in ((groq("k", http), [1]), (llm.gemini("g", http), [2])):
        with pytest.raises(LlmCut) as err:
            provider("p", SCHEMA)
        assert (err.value.code, err.value.reply) == ("bad_reply", {"items": came})


def test_what_groq_wrote_before_the_cut_is_not_asked_of_gemini_again(both_keys: None) -> None:
    asked: list[str] = []
    with pytest.raises(LlmCut):
        from_env(answers(('{"items":[1]}', "length"), ("{}", "STOP"), asked))("p", SCHEMA)
    assert asked == ["groq"]


def test_a_cut_reply_that_cannot_be_read_goes_to_the_other_provider(both_keys: None) -> None:
    asked: list[str] = []
    http = answers(('{"items":[{"num', "length"), ('{"a":1}', "STOP"), asked)
    assert (from_env(http)("p", SCHEMA), asked) == ({"a": 1}, ["groq", "gemini"])


def test_chat_empty_text_is_bad_reply() -> None:
    with pytest.raises(LlmError) as err:
        llm.groq_chat("k", client(groq_reply("  ")))("sys", HISTORY)
    assert err.value.code == "bad_reply"


def test_chat_from_env_falls_back_to_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setenv("GEMINI_API_KEY", "g")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.groq.com":
            return httpx.Response(500)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "From Gemini"}]}}]})

    chat = llm.chat_from_env(client(handler))
    assert chat is not None
    assert chat("sys", HISTORY) == "From Gemini"


def test_chat_from_env_without_keys_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert llm.chat_from_env(client(lambda req: httpx.Response(500))) is None


def test_from_env_treats_empty_model_names_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("GROQ_MODEL", "")
    monkeypatch.setenv("GEMINI_MODEL", "")
    models: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.groq.com":
            models.append(json.loads(req.content)["model"])
            return httpx.Response(500)
        models.append(req.url.path)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"a":1}'}]}}]})

    assert from_env(client(handler))("p", SCHEMA) == {"a": 1}
    assert models[0] == llm.GROQ_MODEL
    assert llm.GEMINI_MODEL in models[1]


def test_chat_waits_20_seconds_per_provider_and_explanations_keep_theirs() -> None:
    seen: list[dict[str, float]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.extensions["timeout"])
        return httpx.Response(500)

    http = client(handler)
    for chat in (llm.groq_chat("k", http), llm.gemini_chat("g", http)):
        with pytest.raises(LlmError):
            chat("sys", HISTORY)
    for explain in (groq("k", http), llm.gemini("g", http)):
        with pytest.raises(LlmError):
            explain("p", SCHEMA)
    assert [t["read"] for t in seen] == [20, 20, 60, 120]
