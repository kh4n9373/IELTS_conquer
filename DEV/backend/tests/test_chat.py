from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from m3_helpers import StudentRef, make_class_with_students, publish_test
from test_attempts import DUE, OPEN, enter, submit_with

from conftest import Harness
from npa_api.shared.api.http import RateLimiter
from npa_api.tutoring.application.ports import LlmError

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
    h.app.state.chat = replace(h.app.state.chat, chat=chat)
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


# A student with an open attempt cannot ask the AI (AIB-07, S10).
class Exam:
    """One class of consenting students. Attempts start at 05:00 and are due at 06:00."""

    def __init__(self, h: Harness, teacher_email: str, students: int) -> None:
        h.create_user(teacher_email, "teacher")
        self.cookie = h.login(teacher_email)
        self.test_id = publish_test(h, self.cookie, answers={1: ["one"], 2: ["two"]})
        self.class_id, self.students = make_class_with_students(h, self.cookie, students)
        for s in self.students:
            h.call(s.cookie, "POST", "/api/consents", {"purpose": "ai_processing", "granted": True})

    def begin(self, h: Harness, student: StudentRef, mode: str = "exam") -> tuple[str, str]:
        body = {
            "testId": self.test_id,
            "classId": self.class_id,
            "opensAt": OPEN,
            "dueAt": DUE,
            "maxAttempts": 1,
            "mode": mode,
        }
        res = h.call(self.cookie, "POST", "/api/assignments", body)
        assert res.status == 201
        return enter(h, student, str(res.json["id"]))


@pytest.fixture(scope="module")
def exam(h: Harness) -> Exam:
    return Exam(h, "chat-exam-teacher@test.local", 8)


@pytest.mark.parametrize(("who", "mode"), [(0, "exam"), (1, "practice")])
def test_open_attempt_locks_chat(h: Harness, exam: Exam, who: int, mode: str) -> None:
    fake = use(h, FakeChat())
    student = exam.students[who]
    with h.later(hours=2):
        exam.begin(h, student, mode)
        res = h.call(student.cookie, "POST", "/api/chat", HELLO)
    assert (res.status, res.json) == (409, {"error": "exam_in_progress"})
    assert fake.calls == []


def test_chat_reopens_on_submit_before_release(h: Harness, exam: Exam) -> None:
    use(h, FakeChat())
    student = exam.students[2]
    with h.later(hours=2):
        attempt, token = exam.begin(h, student)
        assert h.call(student.cookie, "POST", "/api/chat", HELLO).status == 409
        assert submit_with(h, student, attempt, token).status == 200
        # Classmates have not taken the test, so the result is still held back.
        assert h.call(student.cookie, "GET", f"/api/attempts/{attempt}/result").json["released"] is False
        assert h.call(student.cookie, "POST", "/api/chat", HELLO).status == 200


def test_lock_ends_with_the_grace_period_even_if_not_settled(h: Harness, exam: Exam) -> None:
    fake = use(h, FakeChat())
    student = exam.students[3]
    with h.later(hours=2):
        attempt, _ = exam.begin(h, student)
    with h.later(hours=3, seconds=30):
        assert h.call(student.cookie, "POST", "/api/chat", HELLO).status == 409
    assert fake.calls == []
    with h.later(hours=3, seconds=31):
        assert h.call(student.cookie, "POST", "/api/chat", HELLO).status == 200
    row = h.owner_rows("select status from attempts where id = %s", (attempt,))
    assert row == [{"status": "in_progress"}]


def test_one_open_attempt_among_many_locks_chat(h: Harness, exam: Exam) -> None:
    fake = use(h, FakeChat())
    student = exam.students[4]
    with h.later(hours=2):
        exam.begin(h, student)
        attempt, token = exam.begin(h, student)
        assert submit_with(h, student, attempt, token).status == 200
        assert h.call(student.cookie, "POST", "/api/chat", HELLO).status == 409
    assert fake.calls == []


def test_other_students_attempts_do_not_lock_chat(h: Harness, exam: Exam) -> None:
    use(h, FakeChat())
    other = Exam(h, "chat-other-teacher@test.local", 1)
    with h.later(hours=2):
        exam.begin(h, exam.students[5])
        other.begin(h, other.students[0])
        assert h.call(exam.students[6].cookie, "POST", "/api/chat", HELLO).status == 200


def test_earlier_errors_win_over_the_lock(h: Harness, exam: Exam) -> None:
    use(h, FakeChat())
    student = exam.students[7]
    with h.later(hours=2):
        exam.begin(h, student)
        res = h.call(student.cookie, "POST", "/api/chat", {"messages": []})
        assert (res.status, res.json) == (422, {"error": "invalid_chat"})
        h.call(student.cookie, "POST", "/api/consents", {"purpose": "ai_processing", "granted": False})
        res = h.call(student.cookie, "POST", "/api/chat", HELLO)
        assert (res.status, res.json) == (403, {"error": "ai_consent_required"})


# 20 chat requests a minute belong to each student, not to the network they share.
@pytest.fixture
def clock(h: Harness) -> Iterator[list[float]]:
    seconds = [0.0]
    h.app.state.guard.limiter = RateLimiter(clock=lambda: seconds[0])
    yield seconds
    h.app.state.guard.limiter = None


def chat_statuses(h: Harness, cookie: str | None, times: int) -> list[int]:
    return [h.call(cookie, "POST", "/api/chat", HELLO).status for _ in range(times)]


def test_students_behind_one_ip_have_separate_limits(
    h: Harness, student: str, teacher: Any, clock: list[float]
) -> None:
    use(h, FakeChat())
    h.create_user("chat-b@test.local", "student", teacher)
    other = h.login("chat-b@test.local")
    h.call(other, "POST", "/api/consents", {"purpose": "ai_processing", "granted": True})
    assert chat_statuses(h, student, 21) == [200] * 20 + [429]
    assert chat_statuses(h, other, 1) == [200]


def test_one_student_shares_the_limit_across_sessions_and_ips(
    h: Harness, student: str, clock: list[float]
) -> None:
    use(h, FakeChat())
    second_session = h.login("chat@test.local")
    assert second_session != student
    assert chat_statuses(h, student, 10) + chat_statuses(h, second_session, 10) == [200] * 20
    elsewhere = TestClient(h.app, client=("10.0.0.2", 5000))
    assert elsewhere.post("/api/chat", json=HELLO, headers={"cookie": second_session}).status_code == 429


def test_request_21_skips_the_llm_until_the_next_minute(h: Harness, student: str, clock: list[float]) -> None:
    fake = use(h, FakeChat())
    chat_statuses(h, student, 20)
    res = h.call(student, "POST", "/api/chat", HELLO)
    assert (res.status, res.json) == (429, {"error": "rate_limited"})
    assert len(fake.calls) == 20
    clock[0] = 60
    assert chat_statuses(h, student, 1) == [200]


def test_anonymous_chat_is_401_and_uses_nobodys_limit(h: Harness, student: str, clock: list[float]) -> None:
    use(h, FakeChat())
    assert chat_statuses(h, None, 21) == [401] * 21
    assert chat_statuses(h, student, 20) == [200] * 20
