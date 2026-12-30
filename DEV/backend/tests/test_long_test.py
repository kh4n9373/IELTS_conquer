"""A test or a key as long as its fields allow is saved whole; a longer request is stopped (#223)."""

import asyncio
import tracemalloc
from typing import Any
from uuid import uuid4

import pytest
from test_exam_files import asgi_put
from test_manual_tests import create

from conftest import Harness
from npa_api import app as app_module

EMOJI = "😀"  # four bytes, the most one character takes
VIETNAMESE = "Nghiên cứu về rừng ngập mặn ở đồng bằng. "


def fill(text: str, size: int) -> str:
    return (text * size)[:size].strip().ljust(size, ".")


def long_test(text: str, sections: int) -> list[dict[str, Any]]:
    """40 questions, with every text as long as its field allows."""
    options = [f"{letter} {fill(text, 298)}" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]
    question = {
        "questionType": "matching_headings",
        "prompt": fill(text, 2000),
        "options": options,
        "answers": options[:20],
    }
    numbers = [range(40 * i // sections + 1, 40 * (i + 1) // sections + 1) for i in range(sections)]
    return [
        {
            "title": f"Passage {i}",
            "body": fill(text, 50_000),
            "questions": [{"number": n, **question} for n in group],
        }
        for i, group in enumerate(numbers, 1)
    ]


def content(sections: list[dict[str, Any]]) -> list[Any]:
    return [
        (s["title"], s["body"], [(q["number"], q["prompt"], q["options"]) for q in s["questions"]])
        for s in sections
    ]


def teacher(h: Harness) -> str:
    h.create_user(email := f"long-{uuid4().hex}@test.local", "teacher")
    return h.login(email)


@pytest.mark.parametrize(("text", "sections"), [(VIETNAMESE, 3), (EMOJI, 3), (EMOJI, 10)])
def test_the_longest_test_and_key_are_saved_and_read_back_the_same(
    h: Harness, text: str, sections: int
) -> None:
    cookie = teacher(h)
    tid = create(h, cookie)
    sent = long_test(text, sections)
    saved = h.call(cookie, "PUT", f"/api/tests/{tid}/structure", {"sections": sent})
    assert saved.status == 200
    assert content(saved.json["sections"]) == content(sent)
    assert content(h.call(cookie, "GET", f"/api/tests/{tid}").json["sections"]) == content(sent)
    # Step 3 sends the whole key back.
    items = [{"number": q["number"], "answers": q["answers"]} for s in sent for q in s["questions"]]
    stored = h.call(cookie, "GET", f"/api/tests/{tid}/key").json["items"]
    assert [{"number": i["number"], "answers": i["answers"]} for i in stored] == items
    assert h.call(cookie, "PUT", f"/api/tests/{tid}/key/items", {"items": items}).status == 200
    assert h.call(cookie, "POST", f"/api/tests/{tid}/key/review", {"items": items}).status == 200
    assert h.call(cookie, "POST", f"/api/tests/{tid}/publish").status == 200
    changed = {"baseVersion": 1, "items": [i | {"answers": i["answers"][::-1]} for i in items]}
    assert h.call(cookie, "POST", f"/api/tests/{tid}/key/corrections", changed).status == 200


@pytest.mark.parametrize("path", ["structure", "key/items"])
def test_an_endless_test_or_key_is_stopped_while_it_is_read(h: Harness, path: str) -> None:
    cookie = teacher(h)
    # Sent 1 KB at a time: the piece that passes 5 MB is the last one read.
    status, reads = asgi_put(h, cookie, f"/api/tests/{create(h, cookie)}/{path}", {})
    assert (status, reads) == (413, 5 * 1024 + 1)


@pytest.mark.parametrize("cookie", [None, "npa_session=made-up"])
@pytest.mark.parametrize("path", ["structure", "key/items", "key/review", "key/corrections", "import"])
def test_nobody_without_a_session_sends_more_than_64_kb(h: Harness, cookie: str | None, path: str) -> None:
    # 1 KB at a time, with no length given: refused at the first piece over 64 KB.
    assert asgi_put(h, cookie, f"/api/tests/{uuid4()}/{path}", {}) == (401, 65)


def test_a_length_over_the_limit_is_refused_before_the_session_is_looked_up(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    cookie, asked = teacher(h), []
    monkeypatch.setattr(h.app.state.guard, "identity_of", asked.append)
    over = {"content-length": str(30 * 1024 * 1024 + 1)}
    for path in ("tests/import/validate", f"tests/{uuid4()}/structure", "auth/login"):
        assert asgi_put(h, cookie, f"/api/{path}", over) == (413, 0)
    assert asked == []


def test_the_session_of_a_long_body_is_looked_up_once_and_off_the_event_loop(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    cookie, look, on_loop = teacher(h), h.app.state.guard.identity_of, []

    def identity_of(token: str) -> Any:
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return look(token)

    monkeypatch.setattr(h.app.state.guard, "identity_of", identity_of)
    assert asgi_put(h, cookie, f"/api/tests/{uuid4()}/structure", {}) == (413, 5 * 1024 + 1)
    assert on_loop == [False]


def test_a_body_in_tiny_pieces_costs_no_more_than_its_bytes(h: Harness) -> None:
    reads, first, last = 0, 0, 0

    async def receive() -> dict[str, Any]:
        nonlocal reads, first, last
        reads, last = reads + 1, tracemalloc.get_traced_memory()[0]
        first = first or last
        return {"type": "http.request", "body": bytes([120]), "more_body": True}

    async def send(_: Any) -> None: ...

    scope = {"type": "http", "method": "POST", "path": "/api/auth/login", "headers": []}
    tracemalloc.start()
    try:
        asyncio.run(app_module.BodyLimit(h.app)(scope, receive, send))
    finally:
        tracemalloc.stop()
    assert reads == 64 * 1024 + 1
    assert last - first < 256 * 1024


def test_a_refused_body_is_not_waited_for_longer_than_the_time_limit(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The caller never stops sending, whatever its length says."""
    monkeypatch.setattr(app_module, "DISCARD_SECONDS", 0.2)

    async def slowly(self: Any, scope: Any, receive: Any, send: Any) -> None:
        async def trickle() -> Any:
            await asyncio.sleep(0.01)
            return await receive()

        await whole_app(self, scope, trickle, send)

    whole_app = app_module.BodyLimit.__call__
    monkeypatch.setattr(app_module.BodyLimit, "__call__", slowly)
    declared = {"content-length": str(6 * 1024 * 1024)}
    status, reads = asgi_put(h, teacher(h), f"/api/tests/{uuid4()}/structure", declared)
    assert status == 413 and 0 < reads < 30


def test_a_test_over_the_limit_says_so_and_changes_nothing(h: Harness) -> None:
    cookie = teacher(h)
    tid = create(h, cookie)
    url = f"/api/tests/{tid}/structure"
    assert h.call(cookie, "PUT", url, {"sections": [{"title": "Kept"}]}).status == 200
    res = h.call(cookie, "PUT", url, {"sections": [{"title": "Lost", "body": "x" * 5 * 1024 * 1024}]})
    assert (res.status, res.json) == (413, {"error": "too_large"})
    assert [s["title"] for s in h.call(cookie, "GET", f"/api/tests/{tid}").json["sections"]] == ["Kept"]


def test_only_teachers_save_a_long_test(h: Harness) -> None:
    owner = teacher(h)
    tid = create(h, owner)
    other = h.create_user(f"other-{uuid4().hex}@test.local", "teacher")
    h.create_user(email := f"long-{uuid4().hex}@test.local", "student", other)
    body = {"sections": [{"title": f"Long {i}", "body": "x" * 50_000} for i in range(2)]}
    for cookie, status in ((None, 401), (h.login(email), 403), (teacher(h), 404)):
        assert h.call(cookie, "PUT", f"/api/tests/{tid}/structure", body).status == status
