from typing import Any

import pytest

from conftest import Harness
from npa_api.explain.llm import LlmError

HELLO = {"messages": [{"role": "user", "text": "Hi, what is IELTS?"}]}


class FakeChat:
    def __init__(self, reply: str = "IELTS is an English test.", error: str | None = None) -> None:
        self.reply = reply
        self.error = error
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def __call__(self, system: str, messages: list[dict[str, str]]) -> str:
        self.calls.append((system, messages))
        if self.error:
            raise LlmError(self.error)  # type: ignore[arg-type]
        return self.reply


@pytest.fixture(scope="module")
def teacher(h: Harness) -> Any:
    return h.create_user("chat-teacher@test.local", "teacher")


@pytest.fixture(scope="module")
def student(h: Harness, teacher: Any) -> str:
    h.create_user("chat@test.local", "student", teacher)
    cookie = h.login("chat@test.local")
    h.call(cookie, "POST", "/api/consents", {"purpose": "ai_processing", "granted": True})
    return cookie


def use(h: Harness, chat: Any) -> Any:
    h.app.state.ctx.chat = chat
    return chat


def test_student_gets_llm_reply(h: Harness, student: str) -> None:
    fake = use(h, FakeChat())
    turns = [{"role": "assistant", "text": "Hello!"}, {"role": "user", "text": "Tell me more"}]
    history = {"messages": [*HELLO["messages"], *turns]}
    res = h.call(student, "POST", "/api/chat", history)
    assert res.status == 200
    assert res.json == {"reply": "IELTS is an English test."}
    system, messages = fake.calls[0]
    assert "IELTS" in system
    assert messages == [
        {"role": "user", "content": "Hi, what is IELTS?"},
        {"role": "assistant", "content": "Hello!"},
        {"role": "user", "content": "Tell me more"},
    ]


def test_anonymous_is_401(h: Harness) -> None:
    use(h, FakeChat())
    assert h.call(None, "POST", "/api/chat", HELLO).status == 401


def test_without_ai_consent_is_403(h: Harness, teacher: Any) -> None:
    fake = use(h, FakeChat())
    h.create_user("noai@test.local", "student", teacher)
    res = h.call(h.login("noai@test.local"), "POST", "/api/chat", HELLO)
    assert (res.status, res.json) == (403, {"error": "ai_consent_required"})
    assert fake.calls == []


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [{"role": "user", "text": "x" * 1001}],
        [{"role": "user", "text": "hi"}] * 21,
        [{"role": "user", "text": "   "}],
        [{"role": "assistant", "text": "last turn must be the student"}],
    ],
)
def test_too_long_too_many_or_empty_is_422(h: Harness, student: str, messages: list[Any]) -> None:
    fake = use(h, FakeChat())
    res = h.call(student, "POST", "/api/chat", {"messages": messages})
    assert (res.status, res.json) == (422, {"error": "invalid_chat"})
    assert fake.calls == []


@pytest.mark.parametrize(
    ("code", "status"),
    [("rate_limited", 429), ("quota_exceeded", 429), ("provider_error", 502), ("bad_reply", 502)],
)
def test_llm_failure_returns_its_code(h: Harness, student: str, code: str, status: int) -> None:
    use(h, FakeChat(error=code))
    res = h.call(student, "POST", "/api/chat", HELLO)
    assert (res.status, res.json) == (status, {"error": code})


def test_no_keys_configured_is_503(h: Harness, student: str) -> None:
    use(h, None)
    res = h.call(student, "POST", "/api/chat", HELLO)
    assert (res.status, res.json) == (503, {"error": "chat_unavailable"})
