"""Pages that told people to do something they could not do (#314, #318). Invented content only."""

import os
from typing import Any

import pytest
from fakes import make_pdf
from playwright.sync_api import Browser, Page, Route, expect, sync_playwright
from test_m1 import WEB_URL
from test_m1 import (
    servers as servers,  # noqa: PLC0414  (reused fixture: API with in-memory files + web dev server)
)
from test_m3_flow import seed
from test_m3_room import api

SHOTS = os.environ.get("DEAD_ENDS_SHOTS")  # a folder to save screenshots into, when set
SIZES = ((1280, 720), (390, 844))
LANGUAGES = {"vi": "Tiếng Việt", "en": "English"}
CONFIG = "**/api/auth/config"
WITH_GOOGLE = {
    "vi": "Bạn mới? Bấm tiếp tục với Google rồi chọn bạn là học viên hay giáo viên.",
    "en": "New here? Continue with Google, then tell us if you are a student or a teacher.",
}
WITH_INVITE = {
    "vi": "Học viên mới? Mở link mời của lớp do giáo viên gửi để tạo tài khoản.",
    "en": "New student? Open the class invite link from your teacher to create your account.",
}
READING = "Đang đọc đề và tách câu hỏi"
READER_OFF = {"vi": "Hệ thống đọc đề đang chưa chạy", "en": "The reading service is not running right now"}

SCAN = {
    "vi": "PDF này là bản scan nên trang chưa đọc được",
    "en": "This PDF is a scan, so the site cannot read it yet",
}


@pytest.fixture(scope="module")
def browser(servers: None) -> Any:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


def shots(page: Page, name: str, texts: dict[str, str]) -> None:
    """Each text shows in its language, and the page fits a computer and a phone."""
    for lang, text in texts.items():
        for width, height in SIZES:
            page.set_viewport_size({"width": 1280, "height": 720})
            page.get_by_role("button", name=LANGUAGES[lang], exact=True).first.click()
            page.set_viewport_size({"width": width, "height": height})
            expect(page.get_by_text(text)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            if SHOTS:
                page.wait_for_timeout(900)  # let the entrance animation finish
                page.screenshot(path=f"{SHOTS}/{name}-{lang}-{width}.png")
    page.set_viewport_size({"width": 1280, "height": 720})
    page.get_by_role("button", name=LANGUAGES["vi"], exact=True).first.click()


@pytest.mark.e2e
@pytest.mark.parametrize("answer", ["off", "failed", "on"])
def test_the_login_hint_names_google_only_when_it_is_on(browser: Browser, answer: str) -> None:
    page = browser.new_context().new_page()
    page.route("https://accounts.google.com/**", lambda r: r.abort())
    held: list[Route] = []
    page.route(CONFIG, lambda r: held.append(r))
    page.goto(f"{WEB_URL}/login")
    expect(page.get_by_label("Email")).to_be_visible()
    page.wait_for_timeout(500)
    # Not known yet: neither text.
    expect(page.get_by_text(WITH_GOOGLE["vi"])).to_have_count(0)
    expect(page.get_by_text(WITH_INVITE["vi"])).to_have_count(0)
    if answer == "failed":
        held[0].fulfill(status=500, json={"error": "internal"})
    else:
        held[0].fulfill(json={"googleClientId": "invented" if answer == "on" else None})
    shown, hidden = (WITH_GOOGLE, WITH_INVITE) if answer == "on" else (WITH_INVITE, WITH_GOOGLE)
    expect(page.get_by_text(shown["vi"])).to_be_visible()
    expect(page.get_by_text(hidden["vi"])).to_have_count(0)
    shots(page, f"login-google-{answer}", shown)
    page.context.close()


@pytest.mark.e2e
def test_a_file_nobody_reads_says_so_and_leads_on(browser: Browser) -> None:
    page, _ = seed(browser, "dead-ends@test.local", [])
    body = {
        "title": "Đề chờ đọc",
        "sourceType": "self_authored",
        "testType": "course",
        "durationMinutes": 30,
        "authoring": "pdf",
    }
    test = api(page, "POST", "/api/tests", body, 201)["id"]
    url = f"{WEB_URL}/tests/{test}/structure"
    page.clock.install()
    page.goto(url)
    page.get_by_label("PDF đề thi").set_input_files(
        {"name": "invented.pdf", "mimeType": "application/pdf", "buffer": make_pdf(pages=2, text="Zorbs")}
    )
    page.get_by_role("button", name="Tải lên và xử lý").click()
    expect(page.get_by_text(READING)).to_be_visible()

    # A normal wait, also behind another file, keeps the normal page.
    page.clock.fast_forward("14:00")
    page.wait_for_timeout(500)
    expect(page.get_by_text(READING)).to_be_visible()
    # The waiting time counts on while the teacher is elsewhere.
    page.goto(f"{WEB_URL}/tests")
    page.clock.fast_forward("01:00")
    page.goto(url)
    expect(page.get_by_text(READER_OFF["vi"])).to_be_visible()
    expect(page.get_by_text(READING)).to_have_count(0)
    shots(page, "reader-off", READER_OFF)

    # The way out opens the form for a self-written test, which also has the AI import.
    page.get_by_role("link", name="Tạo đề tự soạn").click()
    expect(page.get_by_role("button", name="Tự soạn")).to_have_attribute("aria-pressed", "true")
    page.get_by_label("Tên đề").fill("Đề tự soạn")
    page.get_by_role("button", name="Tiếp tục").click()
    expect(page.get_by_role("button", name="Import từ AI")).to_be_visible()

    # A worker is back: the open page returns to normal without a reload.
    page.goto(url)
    expect(page.get_by_text(READER_OFF["vi"])).to_be_visible()
    parsed = {"sections": [{"title": "Zorbs", "passagePages": [1], "questionPages": [2], "questions": [
        {"number": 1, "questionType": "short_answer", "prompt": "Invented question?", "options": []}
    ]}]}  # fmt: skip
    assert api(page, "POST", "/api/e2e/run-worker", {"structure": parsed})["worked"] is True
    expect(page.get_by_label("Đáp án câu hỏi 1")).to_be_visible(timeout=15_000)
    expect(page.get_by_text(READER_OFF["vi"])).to_have_count(0)

    # A file sent later starts its own wait.
    page.locator("input[type=file]").set_input_files(
        {"name": "again.pdf", "mimeType": "application/pdf", "buffer": make_pdf(pages=2, text="Zorbs again")}
    )
    expect(page.get_by_text(READING)).to_be_visible()
    # A file that failed once was taken by a worker: it waits for its next try, which can be an hour away.
    page.route(
        f"**/api/tests/{test}",
        lambda r: r.fulfill(
            json=r.fetch().json() | {"ocr": {"state": "queued", "errorCode": "quota_exceeded"}}
        ),
    )
    page.reload()
    page.clock.fast_forward("20:00")
    page.wait_for_timeout(500)
    expect(page.get_by_text(READING)).to_be_visible()
    page.context.close()


@pytest.mark.e2e
def test_a_scan_that_no_worker_can_read_says_so_at_once_and_leads_on(browser: Browser) -> None:
    page, _ = seed(browser, "waiting-scan@test.local", [])
    body = {
        "title": "Đề scan",
        "sourceType": "self_authored",
        "testType": "course",
        "durationMinutes": 30,
        "authoring": "pdf",
    }
    test = api(page, "POST", "/api/tests", body, 201)["id"]
    page.goto(f"{WEB_URL}/tests/{test}/structure")
    page.get_by_label("PDF đề thi").set_input_files(
        {"name": "scan.pdf", "mimeType": "application/pdf", "buffer": make_pdf(pages=2, text=None)}
    )
    page.get_by_role("button", name="Tải lên và xử lý").click()
    expect(page.get_by_text(SCAN["vi"])).to_be_visible()
    for wrong in (READING, READER_OFF["vi"]):
        expect(page.get_by_text(wrong)).to_have_count(0)
    shots(page, "scan-waits", SCAN)
    expect(page.get_by_role("link", name="Tạo đề tự soạn")).to_be_visible()
    # A worker with MinerU has it: now it is being read.
    page.route(
        f"**/api/tests/{test}",
        lambda r: r.fulfill(json=r.fetch().json() | {"ocr": {"state": "running", "errorCode": None}}),
    )
    page.reload()
    expect(page.get_by_text(READING)).to_be_visible()
    page.context.close()


@pytest.mark.e2e
@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1440, 900), (390, 844)])
@pytest.mark.parametrize("lang", ["vi", "en"])
def test_the_author_in_a_cap_can_be_clicked(browser: Browser, lang: str, width: int, height: int) -> None:
    context = browser.new_context(viewport={"width": width, "height": height})
    context.add_init_script(f"localStorage.setItem('panxg-lang', '{lang}')")
    page = context.new_page()
    page.goto(WEB_URL)
    author = page.locator("button.au-p3")
    expect(author).to_be_attached()
    page.wait_for_timeout(4000)  # the opening
    page.locator("footer.au").evaluate("el => el.scrollIntoView()")
    page.wait_for_timeout(4000)  # the authors arrive
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/landing-{lang}-{width}.png")
    # Tried at five spots on the picture, the middle first.
    reached = author.evaluate(
        """el => { const b = el.getBoundingClientRect();
        return [[.5, .5], [.5, .25], [.3, .35], [.7, .35], [.5, .7]].map(([x, y]) =>
          el.contains(document.elementFromPoint(b.left + b.width * x, b.top + b.height * y))) }"""
    )
    assert reached == [True] * 5
    # The heading's own text is still on top, so it can be selected.
    on_text = page.locator(".au h2").evaluate(
        """el => { const r = document.createRange(); r.selectNodeContents(el);
        const b = r.getClientRects()[0];
        return el.contains(document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2)) }"""
    )
    assert on_text
    context.close()
