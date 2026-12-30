"""A student meets only real data, and the landing page says what is live (#277). Invented content only."""

import os
import re
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright
from test_m1 import WEB_URL
from test_m1 import (
    servers as servers,  # noqa: PLC0414  (reused fixture: API with in-memory files + web dev server)
)
from test_review_chat_flow import Class

SHOTS = os.environ.get("REAL_DATA_SHOTS")  # a folder to save screenshots into, when set
CONFIG = "**/api/chat/config"
LEFTOVER = re.compile(
    "Dữ liệu mẫu|Sample data|Trả lời mẫu|Sample reply|Việc hôm nay|Bài được giao gần nhất|Chuỗi ngày học|"
    "Tự luyện|Self-practice|Revision|Practice(?! mode)|Analysis|Project|Nguồn|Sources|Trích dẫn|trích nguồn|"
    "Citation|tài liệu|your materials|your files",
    re.IGNORECASE,
)
LANGUAGES = ("English", "Tiếng Việt")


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


def switch_chatbot(page: Page, on: bool) -> None:
    page.unroute(CONFIG)
    page.route(CONFIG, lambda r: r.fulfill(json={"reviewEnabled": on, "chatEnabled": on}))


def check(page: Page, name: str) -> None:
    """No leftover text, and the page fits a wide screen and a phone, in both languages."""
    for language in LANGUAGES:
        for width, height in ((1440, 900), (390, 844)):
            page.set_viewport_size({"width": 1440, "height": 900})
            page.get_by_role("button", name=language, exact=True).first.click()
            page.set_viewport_size({"width": width, "height": height})
            expect(page.locator("body")).not_to_contain_text(LEFTOVER)
            assert page.evaluate("document.documentElement.scrollWidth") <= width, f"{name} {width}"
            if SHOTS:
                page.wait_for_timeout(900)  # let the entrance animation finish
                page.screenshot(path=f"{SHOTS}/{name}-{language[:2]}-{width}.png", full_page=True)
    page.set_viewport_size({"width": 1280, "height": 720})


@pytest.mark.e2e
@pytest.mark.parametrize("chatbot", [False, True])
def test_home_and_menu_hold_only_the_real_parts(c: Class, chatbot: bool) -> None:
    page = c.student
    switch_chatbot(page, chatbot)
    page.goto(f"{WEB_URL}/home")
    areas = ["Chatbot", "Exam"] if chatbot else ["Exam"]
    expect(page.get_by_role("navigation").get_by_role("link")).to_have_text(["Trang chủ", *areas])
    expect(page.get_by_role("heading", level=1)).to_have_text("Trang chủ")
    expect(page.get_by_role("heading", level=2)).to_have_text(["Khu vực học", "Lớp của bạn"])
    study = page.get_by_role("region", name="Khu vực học")
    expect(study.get_by_role("link")).to_have_text(areas)
    expect(page.get_by_text("Room class")).to_be_visible()
    check(page, f"home-chatbot-{'on' if chatbot else 'off'}")
    study.get_by_role("link", name="Exam").click()
    expect(page).to_have_url(f"{WEB_URL}/exams")


@pytest.mark.e2e
def test_exam_is_the_list_of_assigned_tests(c: Class) -> None:
    page = c.student
    c.released()
    page.goto(f"{WEB_URL}/exams")
    expect(page.get_by_role("heading", name="Đề zorb").first).to_be_visible()
    expect(page.get_by_role("tab")).to_have_count(0)
    expect(page.get_by_text("Bài giao ở chế độ Thi tính vào tiến độ chính")).to_be_visible()
    check(page, "exams")


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("chatbot", "old", "new"),
    [
        (True, "/analysis", "/home"),
        (True, "/practice", "/home"),
        (True, "/practice/reading", "/home"),
        (True, "/practice/reading/tfng", "/home"),
        (True, "/chatbot/writing-task-2", "/chatbot"),
        (False, "/chatbot/writing-task-2", "/home"),
        (True, "/assignments", "/assignments"),
        (True, "/exams", "/exams"),
    ],
)
def test_old_links_open_a_page(c: Class, chatbot: bool, old: str, new: str) -> None:
    page = c.student
    switch_chatbot(page, chatbot)
    page.goto(f"{WEB_URL}{old}")
    expect(page).to_have_url(f"{WEB_URL}{new}")
    expect(page.get_by_role("heading", level=1)).to_be_visible()


@pytest.mark.e2e
def test_an_old_result_link_opens_the_result(c: Class) -> None:
    c.student.goto(f"{WEB_URL}/results/{c.released()}")
    expect(c.student.locator(".res-score-big")).to_have_text("1/3")


@pytest.mark.e2e
def test_the_chatbot_is_one_conversation(c: Class) -> None:
    page = c.student
    switch_chatbot(page, True)
    page.goto(f"{WEB_URL}/chatbot")
    expect(page.get_by_role("heading", level=1)).to_have_text("Chatbot")
    question = page.get_by_role("textbox")
    expect(question).to_be_enabled()
    expect(page.get_by_role("tab")).to_have_count(0)
    expect(page.get_by_role("complementary")).to_have_count(0)
    check(page, "chatbot-empty")
    for n, text in ((1, "mấy tin?"), (3, "giờ mấy tin?")):  # the conversation so far goes along
        question.fill(text)
        question.press("Enter")
        expect(page.get_by_text(f"Đã nhận {n} tin.")).to_be_visible()
    check(page, "chatbot-asked")


@pytest.mark.e2e
def test_the_chatbot_without_consent_leads_to_settings(c: Class) -> None:
    page = c.student
    switch_chatbot(page, True)
    c.consent(False)
    page.goto(f"{WEB_URL}/chatbot")
    expect(page.get_by_text("Chatbot đang tắt vì bạn chưa đồng ý dùng AI")).to_be_visible()
    expect(page.get_by_role("textbox")).to_have_count(0)
    check(page, "chatbot-no-consent")
    c.consent(True)


@pytest.mark.e2e
@pytest.mark.parametrize(("width", "height"), [(1440, 900), (1280, 720), (390, 844)])
@pytest.mark.parametrize(
    ("language", "live", "soon", "planned", "review"),
    [
        (
            "Tiếng Việt",
            "Đang mở",
            "Sắp có",
            "Dự kiến",
            ["Chữa bài", "Xem lại câu sai, đọc nhận xét và nguyên nhân lỗi giáo viên ghi."],
        ),
        (
            "English",
            "Live",
            "Soon",
            "Planned",
            ["Review", "Revisit mistakes, read your teacher's comments and the cause of each one."],
        ),
    ],
)
def test_the_road_map_says_what_is_live(
    browser: Browser,
    width: int,
    height: int,
    language: str,
    live: str,
    soon: str,
    planned: str,
    review: list[str],
) -> None:
    context = browser.new_context(
        viewport={"width": width, "height": height}, reduced_motion="reduce", locale="vi-VN"
    )
    page = context.new_page()
    page.goto(WEB_URL)
    page.get_by_role("button", name=language, exact=True).first.click()
    stops = page.locator("#road li")
    expect(stops).to_have_count(5)
    for i, stop in enumerate(stops.all()):
        done = i < 3
        expect(stop).to_contain_text(live if done else soon)
        expect(stop.get_by_text(planned, exact=True)).to_have_count(0 if done else 1)
        expect(stop.get_by_role("link")).to_have_count(1 if done else 0)
    for text in review:
        expect(stops.nth(2)).to_contain_text(text)
    boxes = [card.bounding_box() for card in page.locator("#road li > *").all()]
    for i, a in enumerate(boxes):
        assert a and a["x"] >= 0 and a["x"] + a["width"] <= width
        for b in boxes[i + 1 :]:
            assert b
            apart = (
                a["x"] + a["width"] <= b["x"]
                or b["x"] + b["width"] <= a["x"]
                or a["y"] + a["height"] <= b["y"]
                or b["y"] + b["height"] <= a["y"]
            )
            assert apart, "two stops overlap"
    if SHOTS:
        stops.first.scroll_into_view_if_needed()
        page.wait_for_timeout(900)
        page.locator("#road").screenshot(path=f"{SHOTS}/road-{language[:2]}-{width}.png")
    stops.nth(1).get_by_role("link").click()
    expect(page).to_have_url(f"{WEB_URL}/login")
    context.close()
