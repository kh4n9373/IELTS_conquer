"""What a student sees while the Chatbot and the AI explanations are off (#276). Invented content only."""

import re
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route, expect, sync_playwright
from test_m1 import WEB_URL
from test_m1 import (
    servers as servers,  # noqa: PLC0414  (reused fixture: API with in-memory files + web dev server)
)
from test_review_chat_flow import Class

CONFIG = "**/api/chat/config"
AI_NOTE = "Giải thích do AI soạn"


@pytest.fixture(scope="module")
def browser(servers: None) -> Any:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


@pytest.fixture(scope="module")
def c(browser: Browser) -> Any:
    made = Class(browser)
    yield made
    made.teacher.context.close()
    made.student.context.close()


def no_chatbot(page: Page) -> None:
    expect(page).to_have_url(f"{WEB_URL}/home")
    expect(page.get_by_role("link", name="Practice").first).to_be_visible()
    expect(page.locator("a[href*='chatbot']")).to_have_count(0)
    expect(page.get_by_role("alert")).to_have_count(0)


@pytest.mark.e2e
@pytest.mark.parametrize("failed", [False, True])
def test_a_closed_or_unknown_chatbot_has_no_entry_and_old_links_lead_home(c: Class, failed: bool) -> None:
    page = c.student
    closed: dict[str, Any] = {"json": {"reviewEnabled": False, "chatEnabled": False}}
    error: dict[str, Any] = {"status": 500, "json": {"error": "internal_error"}}
    page.route(CONFIG, lambda r: r.fulfill(**(error if failed else closed)))
    for path in ("/home", "/chatbot", "/chatbot/writing-task-2"):
        with page.expect_response(CONFIG):
            page.goto(f"{WEB_URL}{path}")
        no_chatbot(page)
    page.unroute(CONFIG)


@pytest.mark.e2e
def test_the_chatbot_shows_only_once_it_is_known_to_be_open(c: Class) -> None:
    page = c.student
    held: list[Route] = []
    page.route(CONFIG, lambda r: held.append(r))
    page.goto(f"{WEB_URL}/home")
    no_chatbot(page)
    assert held
    for route in held:
        route.continue_()
    expect(page.locator("a[href='/chatbot']")).to_have_count(2)  # the menu and the home page
    page.unroute(CONFIG)
    page.goto(f"{WEB_URL}/chatbot/writing-task-2")
    expect(page.get_by_role("textbox")).to_be_visible()


@pytest.mark.e2e
def test_the_review_without_explanations_has_no_ai_note_and_no_waiting_box(c: Class) -> None:
    page, attempt = c.student, c.released()

    def off(route: Route) -> None:
        """What the API sends while explanations are off."""
        body = route.fetch().json()
        for i in body["items"]:
            i.update(explanation=None, explanationState="none")
        route.fulfill(json=body)

    url = f"{WEB_URL}/results/{attempt}/review"
    page.goto(url)
    expect(page.get_by_text(AI_NOTE)).to_be_visible()  # on: the texts are being written
    expect(page.locator(".rev-why").first).to_be_visible()
    page.route("**/api/attempts/*/review", off)
    page.goto(url)
    expect(page.locator(".rev-card")).to_have_count(2)  # the wrong and the blank one
    expect(page.get_by_text("moss3", exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile(AI_NOTE))).to_have_count(0)
    expect(page.locator(".rev-why")).to_have_count(0)
    page.unroute("**/api/attempts/*/review")
