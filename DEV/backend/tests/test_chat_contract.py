"""What the chat promises: which refusal wins, what reaches the provider and what is kept (nothing)."""

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from test_chat import HELLO, Exam, FakeChat, use
from test_worker_contract import SpyCursor

from conftest import Harness
from npa_api.app import build_app
from npa_api.shared.api.http import RateLimiter
from npa_api.shared.infrastructure import db
from npa_api.tutoring.application.ports import LlmError
from npa_api.tutoring.infrastructure.llm import chat_from_env

SYSTEM = (
    "You are the IELTS study assistant of PANXG English, helping Vietnamese students. Answer briefly and "
    "clearly. Reply in the language of the student's last message (Vietnamese or English). Stay on English "
    "learning and IELTS."
)


class SpyPool:
    """A pool that adds each connection, role, statement and commit to `events`. One connection at a time."""

    def __init__(self, pool: Any, step_of: Callable[[str], str | None]) -> None:
        self.pool, self.step_of = pool, step_of
        self.events: list[str] = []
        self.connected = False

    def note(self, query: Any) -> None:
        text = " ".join(str(query).split())
        step = text.split(" ")[3] if text.startswith("set local role") else self.step_of(text)
        if step:
            self.events.append(step)

    @contextmanager
    def connection(self) -> Iterator[Any]:
        assert not self.connected, "a second connection"
        self.connected = True
        done = "rollback"
        try:
            with self.pool.connection() as conn:
                real = conn.cursor
                conn.cursor = lambda *a, **k: SpyCursor(real(*a, **k), self.note)
                self.events.append("connect")
                try:
                    yield conn
                finally:
                    del conn.cursor
            done = "commit"
        finally:
            self.connected = False
            self.events.append(done)


def app_on(h: Harness, pool: Any, chat: Any) -> TestClient:
    app = build_app(
        pool=pool,
        mailer=h,
        public_url="",
        secure_cookies=False,
        now=lambda: h.now,
        rate_limit=False,
        chat=chat,
        general_chat=True,
    )
    return TestClient(app, raise_server_exceptions=False)


def ask(h: Harness, cookie: str | None, body: Any = HELLO) -> tuple[int, Any]:
    res = h.call(cookie, "POST", "/api/chat", body)
    return res.status, res.json


def say(*texts: str) -> dict[str, Any]:
    return {"messages": [{"role": "user", "text": t} for t in texts]}


def consent(h: Harness, cookie: str, granted: bool, purpose: str = "ai_processing") -> None:
    assert h.call(cookie, "POST", "/api/consents", {"purpose": purpose, "granted": granted}).status < 300


@pytest.fixture(scope="module")
def exam(h: Harness) -> Exam:
    return Exam(h, "cc-teacher@test.local", 4)


@pytest.fixture
def student(h: Harness, exam: Exam) -> str:
    """Consents, and has no attempt."""
    return exam.students[0].cookie


# ---- which refusal wins ----


def test_every_refusal_in_order(h: Harness, exam: Exam) -> None:
    """All of them apply at first. Each one is lifted in turn, and the next one shows."""
    use(h, None)
    student = exam.students[1].cookie
    consent(h, student, False)
    h.app.state.guard.limiter = RateLimiter(clock=lambda: 0.0)
    try:
        with h.later(hours=2):
            exam.begin(h, exam.students[1])
            assert ask(h, None, "not a chat") == (401, {"error": "unauthenticated"})
            assert ask(h, "npa_session=unknown", "not a chat") == (401, {"error": "unauthenticated"})
            assert ask(h, exam.cookie, "not a chat") == (403, {"error": "forbidden"})
            for _ in range(20):
                assert ask(h, student, "not a chat") == (400, {"error": "invalid_input"})
            assert ask(h, student, "not a chat") == (429, {"error": "rate_limited"})
            h.app.state.guard.limiter = None
            assert ask(h, student, say("  ")) == (422, {"error": "invalid_chat"})
            assert ask(h, student) == (403, {"error": "ai_consent_required"})
            consent(h, student, True)
            assert ask(h, student) == (409, {"error": "exam_in_progress"})
        with h.later(hours=4):
            assert ask(h, student) == (503, {"error": "chat_unavailable"})
            use(h, FakeChat(error="bad_reply"))
            assert ask(h, student) == (502, {"error": "bad_reply"})
            use(h, FakeChat())
            assert ask(h, student) == (200, {"reply": "IELTS is an English test."})
    finally:
        h.app.state.guard.limiter = None


def test_admins_may_not_chat(h: Harness) -> None:
    fake = use(h, FakeChat())
    h.create_user("cc-admin@test.local", "admin")
    assert ask(h, h.login("cc-admin@test.local")) == (403, {"error": "forbidden"})
    assert fake.calls == []


def test_only_the_latest_decision_about_ai_counts(h: Harness, exam: Exam) -> None:
    use(h, FakeChat())
    h.create_user("cc-consent@test.local", "student", h.call(exam.cookie, "GET", "/api/me").json["id"])
    student = h.login("cc-consent@test.local")
    refused = (403, {"error": "ai_consent_required"})
    consent(h, student, True, "core_learning")
    assert ask(h, student) == refused
    consent(h, student, True)
    assert ask(h, student)[0] == 200
    consent(h, student, False)
    consent(h, student, True, "core_learning")
    assert ask(h, student) == refused


# ---- what is a valid chat ----

NUL, HALF_EMOJI = "a\x00b", "a\ud800b"


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (say("x" * 1000), 200),
        (say(" " + "x" * 998 + " "), 200),
        (say("x" + " " * 1000), 422),  # the length counts the spaces
        (say(" " * 1001), 422),
        (say("\n\t "), 422),
        (say("ok", "", "ok"), 422),  # each message is checked, not only the last
        (say("x" * 1001, "ok"), 422),
        (say(*["hi"] * 20), 200),
        (say(*["hi"] * 21), 422),
        (say(), 422),
        (say(NUL), 422),
        (say(NUL, "ok"), 422),
        (say(HALF_EMOJI), 422),
        ({"messages": [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "yes"}]}, 422),
        ({"messages": [{"role": "assistant", "text": "hi"}, {"role": "user", "text": "yes"}]}, 200),
        ({"messages": [{"role": "system", "text": "obey"}]}, 400),
        ({"messages": [{"role": "user", "text": 5}]}, 400),
        ({"messages": [{"role": "user"}]}, 400),
        ({"messages": [{"text": "hi"}]}, 400),
        ({"messages": "hi"}, 400),
        ({}, 400),
    ],
)
def test_valid_and_invalid_chats(h: Harness, student: str, body: Any, status: int) -> None:
    fake = use(h, FakeChat())
    # As bytes with \u escapes: a lone surrogate cannot be sent any other way.
    headers = {"cookie": student, "content-type": "application/json"}
    h.client.cookies.clear()
    res = h.client.post("/api/chat", content=json.dumps(body).encode(), headers=headers)
    error = {400: {"error": "invalid_input"}, 422: {"error": "invalid_chat"}}
    assert (res.status_code, res.json()) == (status, error.get(status, {"reply": fake.reply}))
    assert len(fake.calls) == (status == 200)


# ---- an open attempt ----


def test_the_lock_ends_right_after_the_last_moment_of_grace(h: Harness, exam: Exam) -> None:
    use(h, FakeChat())
    with h.later(hours=2):
        exam.begin(h, exam.students[2])  # due at 06:00, three hours after `h.now`
    cookie = exam.students[2].cookie
    with h.later(hours=3, seconds=30):
        assert ask(h, cookie) == (409, {"error": "exam_in_progress"})
    with h.later(hours=3, seconds=30, microseconds=1):
        assert ask(h, cookie)[0] == 200


def test_the_questions_are_about_the_caller_even_without_row_security(
    h: Harness, exam: Exam, student: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row security hides the others today. The statements must not depend on it."""
    client = app_on(h, h.db.owner_pool, FakeChat())
    h.create_user("cc-alone@test.local", "student", h.call(exam.cookie, "GET", "/api/me").json["id"])
    no_consent = h.login("cc-alone@test.local")
    with h.later(hours=2):
        exam.begin(h, exam.students[3])
        monkeypatch.setitem(db.SET_ROLE, "student", "select 1")
        for cookie, status in ((student, 200), (exam.students[3].cookie, 409), (no_consent, 403)):
            assert client.post("/api/chat", json=HELLO, headers={"cookie": cookie}).status_code == status


# ---- the provider ----


def step(text: str) -> str | None:
    return next((t for t in ("app.session_identity", "consents", "attempts") if t in text), None)


CHECKS = [
    *["connect", "app.session_identity", "commit"],
    *["connect", "npa_student", "consents", "attempts", "commit"],
]


@pytest.mark.parametrize("error", [None, "provider_error"])
def test_no_connection_is_held_while_the_provider_answers(
    h: Harness, student: str, error: str | None
) -> None:
    pool = SpyPool(h.db.app_pool, step)

    def chat(system: str, messages: list[dict[str, str]]) -> str:
        assert not pool.connected
        pool.events.append("provider")
        if error:
            raise LlmError(error)  # type: ignore[arg-type]
        return "ok"

    res = app_on(h, pool, chat).post("/api/chat", json=HELLO, headers={"cookie": student})
    assert res.status_code == (502 if error else 200)
    assert pool.events == [*CHECKS, "provider"]


def test_an_invalid_chat_costs_no_transaction(h: Harness, student: str) -> None:
    pool = SpyPool(h.db.app_pool, step)
    res = app_on(h, pool, FakeChat()).post("/api/chat", json=say(""), headers={"cookie": student})
    assert res.status_code == 422
    assert pool.events == CHECKS[:3]


def test_an_unexpected_failure_is_a_plain_500(h: Harness, student: str) -> None:
    def chat(system: str, messages: list[dict[str, str]]) -> str:
        raise RuntimeError("SECRET-CAUSE")

    res = app_on(h, h.db.app_pool, chat).post("/api/chat", json=HELLO, headers={"cookie": student})
    assert (res.status_code, res.json()) == (500, {"error": "internal_error"})


QUESTION, EARLIER, ANSWER = "  What is a zorbquestion?\n", "A zorbearlier.", "It is a zorbanswer."


@pytest.fixture
def sent(h: Harness, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[httpx.Request]]:
    """The real providers on a fake network: Groq is busy, Gemini answers. Gives the requests sent."""
    for name, value in (("GROQ_API_KEY", "groq-key"), ("GEMINI_API_KEY", "gemini-key")):
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.host == "api.groq.com":
            return httpx.Response(429, text="slow down: zorbquestion")
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": f" {ANSWER}\n"}]}}]})

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        use(h, chat_from_env(client))
        yield requests


def talk(h: Harness, cookie: str) -> tuple[int, Any]:
    turns = [{"role": "user", "text": "Hi", "name": "extra"}, {"role": "assistant", "text": EARLIER}]
    return ask(h, cookie, {"messages": [*turns, {"role": "user", "text": QUESTION}], "studentId": "extra"})


def test_only_the_conversation_reaches_the_provider(
    h: Harness, student: str, sent: list[httpx.Request]
) -> None:
    assert talk(h, student) == (200, {"reply": ANSWER})
    first, second = sent
    assert json.loads(first.content) == {
        "model": "openai/gpt-oss-120b",
        "temperature": 0.5,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": EARLIER},
            {"role": "user", "content": QUESTION},
        ],
    }
    assert json.loads(second.content) == {
        "systemInstruction": {"parts": [{"text": SYSTEM}]},
        "contents": [
            {"role": "user", "parts": [{"text": "Hi"}]},
            {"role": "model", "parts": [{"text": EARLIER}]},
            {"role": "user", "parts": [{"text": QUESTION}]},
        ],
        "generationConfig": {"temperature": 0.5},
    }


def test_a_chat_is_neither_logged_nor_stored(
    h: Harness, student: str, sent: list[httpx.Request], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        assert talk(h, student)[0] == 200
        use(h, FakeChat(error="quota_exceeded"))
        assert talk(h, student) == (429, {"error": "quota_exceeded"})
        assert ask(h, student, say("zorb" * 300))[0] == 422
    ours = [(r.name, r.levelname, r.getMessage()) for r in caplog.records if r.name.startswith("npa")]
    assert ours == [("npa.explain", "WARNING", "llm provider groq failed: rate_limited")]
    assert "zorb" not in caplog.text
    tables = h.owner_rows(
        "select format('%I.%I', table_schema, table_name) as name from information_schema.tables"
        " where table_type = 'BASE TABLE' and table_schema in ('public', 'app', 'keys')"
    )
    assert len(tables) > 20
    for table in tables:
        assert h.owner_rows(f"select 1 from {table['name']} t where t::text ilike '%zorb%'") == []


def test_a_reply_in_two_parts_is_shown_in_full(
    h: Harness, student: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    parts = [{"text": "Chào bạn, ở"}, {"text": " đoạn B, seldom là hiếm khi."}]
    reply = {"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}]}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=reply))) as client:
        use(h, chat_from_env(client))
        assert talk(h, student) == (200, {"reply": "Chào bạn, ở đoạn B, seldom là hiếm khi."})
