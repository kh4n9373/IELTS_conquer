"""AI_EXPLANATIONS and AI_CHAT: off unless the value is 1 (#276). Every text is invented, no AI is called."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from m3_helpers import StudentRef
from test_chat import HELLO, FakeChat
from test_chat_contract import SpyPool, consent, step
from test_explain_db import assign, call
from test_explain_review import explain, review, states
from test_review_chat import WHY, Provider, World, do, use

from conftest import Harness
from npa_api import server
from npa_api.app import build_app
from npa_api.testing import url_for

VALUES = [("1", True), (None, False), ("", False), ("0", False), ("true", False), (" 1", False)]
UNAVAILABLE = (503, {"error": "chat_unavailable"})


@pytest.fixture(scope="module")
def off(h: Harness) -> Iterator[Harness]:
    """The same database behind an app with the default switches. A provider is set, the review chat is on."""
    out = Harness(db=h.db, client=None)  # type: ignore[arg-type]
    app = build_app(
        pool=h.db.app_pool,
        mailer=out,
        public_url="",
        secure_cookies=False,
        now=lambda: out.now,
        rate_limit=False,
        chat=FakeChat(),
        review_chat=True,
    )
    with TestClient(app) as client:
        out.client = client
        yield out


@pytest.fixture(autouse=True)
def clean(h: Harness) -> None:
    h.owner_rows("delete from explain_jobs")
    h.owner_rows("delete from keys.question_explanations")


def jobs(h: Harness) -> int:
    return len(h.owner_rows("select id from explain_jobs"))


def teacher_review(h: Harness, w: World, attempt: str) -> Any:
    with h.later(hours=3):
        res = h.call(w.teacher, "GET", f"/api/attempts/{attempt}/review")
    assert res.status == 200
    return res.json


def finished(off: Harness) -> tuple[World, StudentRef, str]:
    """1 wrong, 2 right, 3 blank."""
    w = World(off)
    assignment, [student] = w.assign()
    return w, student, do(off, student, assignment, {1: "A", 2: "NOT GIVEN"})


# ---- the settings ----


@pytest.mark.parametrize(("value", "on"), VALUES)
@pytest.mark.parametrize("name", ["AI_EXPLANATIONS", "AI_CHAT"])
def test_only_the_value_1_turns_a_switch_on(
    h: Harness, monkeypatch: pytest.MonkeyPatch, name: str, value: str | None, on: bool
) -> None:
    monkeypatch.setenv("DATABASE_URL", url_for(h.db.name, "npa_app"))
    for other in ("AI_EXPLANATIONS", "AI_CHAT", "AI_REVIEW_CHAT"):
        monkeypatch.delenv(other, raising=False)
    if value is not None:
        monkeypatch.setenv(name, value)
    with TestClient(server.create_app()) as client:
        state = client.app.state  # type: ignore[attr-defined]
        found = {"AI_EXPLANATIONS": state.review.queries.explanations, "AI_CHAT": state.chat.enabled}
        assert found == {"AI_EXPLANATIONS": False, "AI_CHAT": False} | {name: on}
        assert state.review_chat.enabled is False


# ---- explanations off ----


def test_a_student_gets_no_explanation_and_keeps_the_rest(off: Harness) -> None:
    w, student, attempt = finished(off)
    explain(off, w.test_id, 1, "SECRET-WHY", {"a": "SECRET-A"})
    call(off, "select app.explain_enqueue(%s)", w.test_id)  # an old job still waits
    w.feedback(attempt, 1, "Đọc lại đoạn 1.")
    with off.later(hours=3):
        cause = {"cause": "vocabulary"}
        assert off.call(w.teacher, "PUT", f"/api/attempts/{attempt}/causes/1", cause).status == 200
    body = review(off, student, attempt)
    assert states(body) == ["none"] * 3
    assert [q["explanation"] for q in body["items"]] == [None] * 3
    assert "SECRET" not in json.dumps(body)
    one = body["items"][0]
    assert (one["answer"], one["correct"], one["key"]) == ("A", False, ["B"])
    assert (one["comment"]["text"], one["cause"]) == ("Đọc lại đoạn 1.", "vocabulary")
    with off.later(hours=3):
        result = off.call(student.cookie, "GET", f"/api/attempts/{attempt}/result").json
    assert (result["correct"], result["total"], len(result["comments"])) == (1, 3, 1)


def test_the_teacher_still_reads_what_was_written_and_nothing_is_pending(off: Harness) -> None:
    w, _, attempt = finished(off)
    explain(off, w.test_id, 1, "WHY-1", {"a": "WHY-A"})
    call(off, "select app.explain_enqueue(%s)", w.test_id)
    body = teacher_review(off, w, attempt)
    assert states(body) == ["ready", "none", "none"]
    assert body["items"][0]["explanation"] == {"correct": "WHY-1", "chosen": "WHY-A"}


def test_assigning_correcting_and_reading_ask_for_nothing(off: Harness) -> None:
    w = World(off)
    assignment, [student] = assign(off, w.teacher, w.test_id)
    assert jobs(off) == 0
    attempt = do(off, student, assignment, {1: "A"})
    review(off, student, attempt)
    teacher_review(off, w, attempt)
    assert jobs(off) == 0
    w.correct_key(1, "A")
    assert jobs(off) == 0


def test_the_review_chat_does_not_get_a_hidden_explanation(h: Harness, off: Harness) -> None:
    w, student, attempt = finished(off)
    explain(off, w.test_id, 1, "SECRET-WHY", {"a": "SECRET-A"})
    sent = {}
    for name, app in (("off", off), ("on", h)):
        fake = use(app, Provider())
        with app.later(hours=3):
            url = f"/api/attempts/{attempt}/chat"
            assert app.call(student.cookie, "POST", url, WHY).status == 200
        sent[name] = json.dumps(fake.calls)
    assert "SECRET-WHY" in sent["on"]
    assert "SECRET" not in sent["off"]


def test_a_test_assigned_while_off_is_written_after_switching_on(h: Harness, off: Harness) -> None:
    _, student, attempt = finished(off)
    assert (states(review(off, student, attempt)), jobs(off)) == (["none"] * 3, 0)
    assert (states(review(h, student, attempt)), jobs(h)) == (["pending"] * 3, 1)


def test_a_key_corrected_while_off_keeps_the_old_explanation_hidden(h: Harness, off: Harness) -> None:
    w, student, attempt = finished(off)
    explain(off, w.test_id, 1, "OLD-WHY", {"a": "OLD-A"})
    assert "OLD-WHY" in json.dumps(review(h, student, attempt))
    w.correct_key(1, "A")
    assert "OLD" not in json.dumps(review(h, student, attempt))


# ---- the chatbot off ----


def test_the_chat_is_refused_before_anything_is_read_or_sent(h: Harness, off: Harness) -> None:
    _, student, _ = finished(off)
    consent(h, student.cookie, False)
    pool, fake = SpyPool(h.db.app_pool, step), FakeChat()
    app = build_app(
        pool=pool,  # type: ignore[arg-type]
        mailer=h,
        public_url="",
        secure_cookies=False,
        now=lambda: h.now,
        rate_limit=False,
        chat=fake,
    )
    res = TestClient(app).post("/api/chat", json=HELLO, headers={"cookie": student.cookie})
    assert (res.status_code, res.json()) == UNAVAILABLE
    assert pool.events == ["connect", "app.session_identity", "commit"] and fake.calls == []


@pytest.mark.parametrize(
    ("setting", "provider", "open_"),
    [(True, True, True), (True, False, False), (False, True, False), (False, False, False)],
)
def test_the_page_is_told_the_chatbot_is_open_only_with_the_setting_and_a_provider(
    h: Harness, off: Harness, setting: bool, provider: bool, open_: bool
) -> None:
    _, student, _ = finished(off)
    app = build_app(
        pool=h.db.app_pool,
        mailer=h,
        public_url="",
        secure_cookies=False,
        now=lambda: h.now,
        chat=FakeChat() if provider else None,
        general_chat=setting,
    )
    res = TestClient(app).get("/api/chat/config", headers={"cookie": student.cookie})
    assert res.json() == {"reviewEnabled": False, "chatEnabled": open_}
