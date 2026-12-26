"""A student asks the AI about a released attempt on the Result. The AI is scripted, the texts invented."""

import json
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from playwright.sync_api import Browser, Locator, Page, Request, Route, expect, sync_playwright
from test_m1 import WEB_URL
from test_m1 import (
    servers as servers,  # noqa: PLC0414  (reused fixture: API with in-memory files + web dev server)
)
from test_m3_flow import seed, student_page
from test_m3_room import api

SHOTS = os.environ.get("REVIEW_CHAT_SHOTS")  # a folder to save screenshots into, when set
WHY = "Vì sao câu 3 sai?"
CLOSED = "Phần hỏi AI về bài này chưa mở. Điểm, đáp án và nhận xét của giáo viên vẫn xem bình thường."
CLOSED_EN = (
    "Asking the AI about this work is not open yet. Your score, the answers and your teacher's comments "
    "still show."
)
NOTE = "Đọc kỹ dòng đầu của bài."
SECTION = {
    "title": "Zorbs",
    "body": "Zorbs live in caves and eat moss.\nNobody has seen one swim.",
    "questions": [
        {"number": n, "questionType": "short_answer", "prompt": f"Invented question {n}?", "options": []}
        for n in (1, 2, 3)
    ],
}
KEY = [{"number": n, "answers": [f"moss{n}"]} for n in (1, 2, 3)]


@pytest.fixture(scope="module")
def browser(servers: None) -> Any:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


class Class:
    """A teacher, one student who agreed to the AI, and tests that release their result on submit."""

    def __init__(self, browser: Browser) -> None:
        name = uuid4().hex[:8]
        self.teacher, self.class_id = seed(browser, f"rc-t-{name}@test.local", [f"rc-s-{name}@test.local"])
        self.student = student_page(browser, f"rc-s-{name}@test.local")
        self.consent(True)

    def consent(self, granted: bool) -> None:
        api(self.student, "POST", "/api/consents", {"purpose": "ai_processing", "granted": granted}, 204)

    def start(self) -> str:
        """Gives the class a new test, and starts it as the student."""
        body = {
            "title": "Đề zorb",
            "sourceType": "self_authored",
            "testType": "course",
            "durationMinutes": 30,
            "authoring": "manual",
        }
        test = api(self.teacher, "POST", "/api/tests", body, 201)["id"]
        api(self.teacher, "PUT", f"/api/tests/{test}/structure", {"sections": [SECTION]})
        api(self.teacher, "PUT", f"/api/tests/{test}/key/items", {"items": KEY})
        api(self.teacher, "POST", f"/api/tests/{test}/key/review", {"items": KEY})
        api(self.teacher, "POST", f"/api/tests/{test}/publish")
        now = datetime.now(UTC)
        assignment = {
            "testId": test,
            "classId": self.class_id,
            "opensAt": (now - timedelta(hours=1)).isoformat(),
            "dueAt": (now + timedelta(hours=6)).isoformat(),
            "maxAttempts": 1,
            "mode": "exam",
            "releasePolicy": "after_submit",
        }
        given = api(self.teacher, "POST", "/api/assignments", assignment, 201)["id"]
        made = api(self.student, "POST", f"/api/my/assignments/{given}/attempts", {"device": "desktop"})
        return str(made["attemptId"])

    def submit(self, attempt: str) -> None:
        """Question 1 right, 2 blank, 3 wrong."""
        token = api(self.student, "POST", f"/api/attempts/{attempt}/claim")["writerToken"]
        items = [
            {"number": n, "value": v, "markedForReview": False, "seq": 1} for n, v in ((1, "moss1"), (3, "x"))
        ]
        url = f"/api/attempts/{attempt}"
        api(self.student, "PUT", f"{url}/answers", {"writerToken": token, "items": items})
        api(self.student, "POST", f"{url}/submit", {"writerToken": token})

    def released(self) -> str:
        attempt = self.start()
        self.submit(attempt)
        return attempt

    def open(self, attempt: str) -> Locator:
        self.student.goto(f"{WEB_URL}/results/{attempt}")
        return panel(self.student)


@pytest.fixture
def c(browser: Browser) -> Any:
    made = Class(browser)
    yield made
    made.teacher.context.close()
    made.student.context.close()


def panel(page: Page) -> Locator:
    return page.get_by_role("region", name=re.compile("^(Chữa bài với agent|Review with the agent)$"))


def box(page: Page) -> Locator:
    return panel(page).get_by_role("textbox")


def mine(page: Page, text: str) -> Locator:
    """The student's question in the conversation."""
    return panel(page).locator("li.cb-me").filter(has_text=text)


def ask(page: Page, text: str) -> None:
    box(page).fill(text)
    box(page).press("Enter")


def bodies(page: Page) -> list[dict[str, Any]]:
    """The body of every question sent from now on."""
    sent: list[dict[str, Any]] = []

    def on(request: Request) -> None:
        if request.method == "POST" and request.url.endswith("/chat"):
            sent.append(json.loads(request.post_data or ""))

    page.on("request", on)
    return sent


def shot(page: Page, name: str) -> None:
    """The page must fit 360 px and 1280 px in both languages. Saves pictures when asked."""
    for language in ("English", "Tiếng Việt"):
        for width, height in ((1280, 900), (360, 740)):
            page.set_viewport_size({"width": 1280, "height": 900})
            page.get_by_role("button", name=language, exact=True).first.click()
            page.set_viewport_size({"width": width, "height": height})
            assert page.evaluate("document.documentElement.scrollWidth") <= width, f"{name} {width}"
            inside = panel(page).evaluate("e => e.scrollWidth <= e.clientWidth")
            assert inside, f"{name} {width}: the panel is cut"
            if SHOTS:
                page.wait_for_timeout(700)  # let the entrance animation finish
                panel(page).screenshot(path=f"{SHOTS}/{name}-{language[:2]}-{width}.png")
    page.set_viewport_size({"width": 1280, "height": 720})


@pytest.mark.e2e
def test_a_question_gets_a_labelled_reply_with_its_quote_and_only_the_conversation_is_sent(c: Class) -> None:
    page, sent = c.student, bodies(c.student)
    loaded: list[str] = []
    page.on("request", lambda r: loaded.append(r.url) if r.url.endswith("/loaded") else None)
    agent = c.open(c.released())
    expect(agent.get_by_role("button", name="Gửi")).to_be_disabled()
    box(page).fill("   ")
    expect(agent.get_by_role("button", name="Gửi")).to_be_disabled()
    box(page).press("Enter")
    expect(box(page)).to_have_attribute("maxlength", "1000")

    held: list[Route] = []
    page.route("**/api/attempts/*/chat", lambda r: held.append(r))
    box(page).fill(WHY)
    agent.get_by_role("button", name="Gửi").dblclick()
    expect(mine(page, WHY)).to_be_visible()  # before the reply is there
    expect(agent.get_by_text("Đang trả lời…")).to_be_visible()
    expect(box(page)).to_have_value("")
    box(page).fill("Câu tiếp theo")
    box(page).press("Enter")  # one at a time, and the text stays
    expect(box(page)).to_have_value("Câu tiếp theo")
    shot(page, "1-thinking")
    assert len(held) == 1
    held[0].continue_()
    reply = agent.get_by_role("listitem").filter(has=page.get_by_text("moss3", exact=True)).first
    expect(reply).to_contain_text("Trợ lý AI")
    expect(reply.locator("strong")).to_have_text("moss3")
    expect(reply.locator("ul li").first).to_have_text('Bài đọc viết "Zorbs live in caves and eat moss".')
    expect(reply.locator("ul")).to_have_css("list-style-type", "disc")  # the global reset hides markers
    expect(reply).to_contain_text("<img src=x onerror=document.title=1>")
    expect(agent.locator("img, a")).to_have_count(0)
    assert loaded == [] and page.title() != "1"
    expect(agent.get_by_text("Đang trả lời…")).to_have_count(0)
    shot(page, "2-reply")

    page.unroute("**/api/attempts/*/chat")
    ask(page, "mấy tin?")
    expect(agent.get_by_text("Đã nhận 3 tin.")).to_be_visible()
    assert [set(b) for b in sent] == [{"messages"}, {"messages"}]
    assert sent[0] == {"messages": [{"role": "user", "text": WHY}]}
    assert [m["role"] for m in sent[1]["messages"]] == ["user", "assistant", "user"]
    assert all(set(m) == {"role", "text"} for m in sent[1]["messages"])

    page.reload()
    expect(box(page)).to_be_visible()
    expect(mine(page, WHY)).to_have_count(0)


@pytest.mark.e2e
def test_at_most_20_messages_of_1000_characters_are_sent(c: Class) -> None:
    page, sent = c.student, bodies(c.student)
    agent = c.open(c.released())
    long = {"reply": "😀" * 1500}
    page.route("**/api/attempts/*/chat", lambda r: r.fulfill(json=long))
    for n in range(1, 13):
        ask(page, f"tin {n}")
        expect(agent.get_by_text("😀")).to_have_count(n)
    last = sent[-1]["messages"]
    assert len(last) == 20 and last[-1] == {"role": "user", "text": "tin 12"}
    assert {len(m["text"]) for m in last if m["role"] == "assistant"} == {1000}


@pytest.mark.e2e
def test_the_teachers_comment_stands_above_the_ai_and_reaches_it(c: Class) -> None:
    attempt = c.released()
    page, agent = c.student, c.open(attempt)
    expect(box(page)).to_be_visible()
    api(c.teacher, "PUT", f"/api/attempts/{attempt}/comments/3", {"text": NOTE})
    page.reload()
    note = page.get_by_role("region", name="Nhận xét của giáo viên")
    expect(note).to_contain_text(NOTE)
    expect(agent).to_contain_text("được ưu tiên hơn câu trả lời của AI")
    ask(page, WHY)
    expect(agent).to_contain_text(f"Giáo viên: {NOTE}")
    above, below = note.bounding_box(), agent.bounding_box()
    assert above and below and above["y"] < below["y"]


@pytest.mark.e2e
def test_a_reply_with_a_false_quote_is_replaced_by_a_message(c: Class) -> None:
    page, agent = c.student, c.open(c.released())
    ask(page, "trích bịa câu 3")
    expect(agent.get_by_role("alert")).to_have_text(
        "Câu trả lời này chưa qua được bước kiểm tra nên không hiện. Bạn hỏi lại thử nhé."
    )
    assert "zorb queen" not in page.content()


@pytest.mark.e2e
def test_a_failed_question_goes_back_to_the_box_and_is_sent_again_with_one_click(c: Class) -> None:
    page, sent = c.student, bodies(c.student)
    agent = c.open(c.released())
    url, failed = "**/api/attempts/*/chat", "AI chưa trả lời được, thử lại sau nhé."
    page.route(url, lambda r: r.abort())  # the network is gone
    ask(page, WHY)
    alert = agent.get_by_role("alert")
    expect(alert).to_have_text(failed)
    expect(box(page)).to_have_value(WHY)
    expect(box(page)).to_be_focused()
    shot(page, "3-failed")
    page.unroute(url)
    page.route(url, lambda r: r.fulfill(status=200, body=""))  # the reply is lost on its way
    agent.get_by_role("button", name="Gửi").click()
    expect(alert).to_have_count(1)
    expect(box(page)).to_have_value(WHY)
    expect(box(page)).to_be_focused()  # not lost with the button that was clicked
    page.unroute(url)

    # The rest of the page still works.
    expect(page.get_by_text("1/3").first).to_be_visible()
    page.get_by_role("button", name="Câu 3: Sai").click()
    expect(page.locator("#res-q-3")).to_be_focused()
    expect(page.get_by_role("link", name=re.compile("Chi tiết"))).to_be_visible()

    agent.get_by_role("button", name="Gửi").click()
    expect(agent.get_by_text("moss3", exact=True)).to_be_visible()
    expect(mine(page, WHY)).to_have_count(1)
    expect(alert).to_have_count(0)
    assert sent == [{"messages": [{"role": "user", "text": WHY}]}] * 3

    # Text typed meanwhile is kept, and so is the failed question. It is not sent with the next one.
    held: list[Route] = []
    page.route(url, lambda r: held.append(r))
    ask(page, "hỏng câu 1")
    box(page).fill("mấy tin rồi?")
    held[0].continue_()
    expect(alert).to_have_text(failed)
    expect(box(page)).to_have_value("mấy tin rồi?")
    expect(mine(page, "hỏng câu 1")).to_be_visible()
    page.unroute(url)
    box(page).press("Enter")
    expect(agent.get_by_text("Đã nhận 3 tin.")).to_be_visible()
    assert "hỏng" not in json.dumps(sent[-1], ensure_ascii=False)


@pytest.mark.e2e
def test_each_refusal_has_its_own_message_in_both_languages(c: Class) -> None:
    page, agent = c.student, c.open(c.released())
    alert = agent.get_by_role("alert")
    refusal: dict[str, Any] = {}
    page.route("**/api/attempts/*/chat", lambda r: r.fulfill(**refusal))
    asked = 0
    for status, code, vi, en in (
        (409, "exam_in_progress", "Bạn đang có bài làm dở", "You have a test in progress"),
        (429, "rate_limited", "AI đang bận", "The AI is busy"),
        (429, "quota_exceeded", "AI đang bận", "The AI is busy"),
        (502, "reply_withheld", "chưa qua được bước kiểm tra", "did not pass our check"),
        (503, "review_chat_off", CLOSED, CLOSED_EN),
        (503, "chat_unavailable", CLOSED, CLOSED_EN),
        (502, "provider_error", "AI chưa trả lời được", "The AI could not answer"),
        (500, "secret-detail", "AI chưa trả lời được", "The AI could not answer"),
    ):
        refusal.update(status=status, json={"error": code})
        ask(page, code.replace("_", " "))
        asked += 1
        expect(alert).to_have_count(asked)
        expect(alert.last).to_contain_text(vi)
        page.get_by_role("button", name="English", exact=True).first.click()
        expect(alert.last).to_contain_text(en)
        page.get_by_role("button", name="Tiếng Việt", exact=True).first.click()
        assert code not in (alert.last.text_content() or "")
    page.unroute("**/api/attempts/*/chat")
    shot(page, "4-refusals")
    ask(page, "hết lượt")  # from the AI itself
    expect(alert.last).to_contain_text("AI đang bận")


@pytest.mark.e2e
def test_an_open_attempt_on_another_test_locks_the_questions(c: Class) -> None:
    page, agent = c.student, c.open(c.released())
    expect(box(page)).to_be_visible()
    other = c.start()
    ask(page, WHY)
    expect(agent.get_by_role("alert")).to_contain_text("Bạn đang có bài làm dở")
    c.submit(other)
    agent.get_by_role("button", name="Gửi").click()
    expect(agent.get_by_text("moss3", exact=True)).to_be_visible()


@pytest.mark.e2e
def test_closed_without_consent_and_broken_show_no_input(c: Class) -> None:
    page, attempt = c.student, c.released()
    agent, config = panel(page), "**/api/chat/config"
    off = "Bạn chưa đồng ý dùng AI"

    page.route(config, lambda r: r.fulfill(json={"reviewEnabled": False}))
    for granted in (True, False):
        c.consent(granted)
        c.open(attempt)
        expect(agent.get_by_text(CLOSED)).to_be_visible()
        expect(box(page)).to_have_count(0)
        expect(agent.get_by_role("button")).to_have_count(0)
        assert agent.inner_text().split("\n")[-1] == CLOSED  # one line and nothing else
        expect(agent).not_to_contain_text(re.compile("mẫu|ví dụ"))
    shot(page, "5-closed")
    page.get_by_role("button", name="English", exact=True).first.click()
    expect(agent.get_by_text(CLOSED_EN)).to_be_visible()
    expect(agent).not_to_contain_text(re.compile("sample|e\\.g\\.", re.I))
    page.get_by_role("button", name="Tiếng Việt", exact=True).first.click()

    page.unroute(config)
    c.open(attempt)
    expect(agent).to_contain_text(off)
    expect(agent.get_by_role("link", name="Cài đặt")).to_be_visible()
    expect(box(page)).to_have_count(0)

    c.consent(True)
    for url in (config, "**/api/consents"):
        page.route(url, lambda r: r.fulfill(status=500, json={"error": "internal_error"}))
        c.open(attempt)
        expect(agent).to_contain_text("Agent đang lỗi")
        expect(box(page)).to_have_count(0)
        expect(page.get_by_text("1/3").first).to_be_visible()
        page.unroute(url)

    # Until the state is known there is no input to type into.
    held: list[Route] = []
    page.route(config, lambda r: held.append(r))
    c.open(attempt)
    expect(agent.get_by_role("status")).to_be_visible()
    expect(box(page)).to_have_count(0)
    held[0].continue_()
    expect(box(page)).to_be_enabled()


def reconnect(page: Page, url: str) -> None:
    """The network drops and returns, so the page loads its data again. Waits for the answer from `url`."""
    page.context.set_offline(True)
    with page.expect_response(url):
        page.context.set_offline(False)
    page.wait_for_timeout(300)  # let the page show what it got


@pytest.mark.e2e
@pytest.mark.parametrize("url", ["**/api/chat/config", "**/api/consents", "**/api/attempts/*/result"])
def test_a_failed_reload_after_reconnecting_keeps_the_conversation_and_the_draft(c: Class, url: str) -> None:
    page, agent = c.student, c.open(c.released())
    ask(page, WHY)
    expect(agent.get_by_text("moss3", exact=True)).to_be_visible()
    box(page).fill("đang gõ dở")
    page.route(url, lambda r: r.fulfill(status=500, json={"error": "internal_error"}))
    reconnect(page, url)
    expect(box(page)).to_have_value("đang gõ dở")
    expect(mine(page, WHY)).to_be_visible()
    expect(agent.get_by_text("moss3", exact=True)).to_be_visible()
    expect(page.get_by_text("Agent đang lỗi")).to_have_count(0)
    page.unroute(url)
    box(page).fill("mấy tin?")
    box(page).press("Enter")
    expect(agent.get_by_text("Đã nhận 3 tin.")).to_be_visible()


@pytest.mark.e2e
def test_a_reload_that_says_closed_or_no_consent_is_followed(c: Class) -> None:
    page, attempt, config = c.student, c.released(), "**/api/chat/config"
    agent = c.open(attempt)
    expect(box(page)).to_be_visible()
    c.consent(False)
    reconnect(page, "**/api/consents")
    expect(agent).to_contain_text("Bạn chưa đồng ý dùng AI")
    expect(box(page)).to_have_count(0)
    c.consent(True)
    reconnect(page, "**/api/consents")
    expect(box(page)).to_be_visible()
    page.route(config, lambda r: r.fulfill(json={"reviewEnabled": False}))
    reconnect(page, config)
    expect(agent.get_by_text(CLOSED)).to_be_visible()
    expect(box(page)).to_have_count(0)


@pytest.mark.e2e
def test_the_result_shows_the_error_when_its_first_load_fails(c: Class) -> None:
    page, attempt, url = c.student, c.released(), "**/api/attempts/*/result"
    page.route(url, lambda r: r.fulfill(status=500, json={"error": "internal_error"}))
    c.open(attempt)
    expect(page.get_by_role("alert")).to_be_visible()
    expect(panel(page)).to_have_count(0)
    page.unroute(url)
    page.get_by_role("button", name="Thử lại").click()
    expect(box(page)).to_be_visible()


@pytest.mark.e2e
def test_the_chatbot_keeps_its_box_when_a_reload_fails_but_not_when_the_first_load_does(c: Class) -> None:
    page, url = c.student, "**/api/consents"
    page.goto(f"{WEB_URL}/chatbot/writing-task-2")
    draft = page.get_by_role("textbox")
    draft.fill("đang gõ dở")
    page.route(url, lambda r: r.fulfill(status=500, json={"error": "internal_error"}))
    reconnect(page, url)
    expect(draft).to_have_value("đang gõ dở")
    expect(draft).to_be_enabled()
    page.reload()
    expect(page.get_by_text("Chatbot đang lỗi")).to_be_visible()
    expect(draft).to_have_count(0)


@pytest.mark.e2e
def test_a_numbered_list_shows_numbers_and_its_items_have_no_bubble(c: Class) -> None:
    page, agent = c.student, c.open(c.released())
    steps = {"reply": "Các bước:\n1. Đọc câu hỏi\n2. Tìm từ khóa"}
    page.route("**/api/attempts/*/chat", lambda r: r.fulfill(json=steps))
    ask(page, WHY)
    numbered = agent.locator("ol")
    expect(numbered.locator("li")).to_have_text(["Đọc câu hỏi", "Tìm từ khóa"])
    expect(numbered).to_have_css("list-style-type", "decimal")  # the global reset hides markers
    for item in numbered.locator("li").all():
        expect(item).to_have_css("display", "list-item")  # any other display drops the number
        expect(item).to_have_css("border-left-width", "0px")
        expect(item).to_have_css("background-color", "rgba(0, 0, 0, 0)")


@pytest.mark.e2e
def test_a_conversation_and_its_late_reply_stay_with_their_attempt(c: Class) -> None:
    first, second = c.released(), c.released()
    page, agent = c.student, c.open(second)
    expect(box(page)).to_be_visible()

    def go(attempt: str) -> None:
        """Moves inside the app, as the browser's back button does: the page does not load again."""
        page.evaluate(
            "url => { history.pushState(null, '', url); dispatchEvent(new PopStateEvent('popstate')) }",
            f"/results/{attempt}",
        )
        expect(page).to_have_url(f"{WEB_URL}/results/{attempt}")

    go(first)  # both results are in the cache from here on, so the panel changes without a loading page
    expect(box(page)).to_be_visible()
    held: list[Route] = []
    page.route("**/api/attempts/*/chat", lambda r: held.append(r))
    ask(page, WHY)
    expect(mine(page, WHY)).to_be_visible()
    box(page).fill("chưa gửi")
    go(second)
    expect(mine(page, WHY)).to_have_count(0)
    expect(box(page)).to_have_value("")
    with page.expect_response("**/api/attempts/*/chat"):
        held[0].continue_()
    page.wait_for_timeout(300)
    expect(agent.get_by_text("moss3", exact=True)).to_have_count(0)
    page.unroute("**/api/attempts/*/chat")
    ask(page, "mấy tin?")
    expect(agent.get_by_text("Đã nhận 1 tin.")).to_be_visible()


@pytest.mark.e2e
def test_a_result_that_is_not_released_has_no_agent(c: Class) -> None:
    attempt = c.released()
    hidden = {"released": False, "status": "submitted", "expectedAt": "2026-12-30T00:00:00Z"}
    hidden |= {"testTitle": "Đề zorb", "submittedAt": "2026-12-25T00:00:00Z"}
    c.student.route("**/result", lambda r: r.fulfill(json=hidden))
    c.open(attempt)
    expect(c.student.get_by_role("heading", name="Đã nộp bài")).to_be_visible()
    expect(panel(c.student)).to_have_count(0)
