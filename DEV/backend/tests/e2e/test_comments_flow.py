"""A teacher comments on questions and the student reads each comment at that question. Invented text."""

import json
import os
import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route, expect, sync_playwright
from test_m1 import PASSWORD, WEB_URL, login
from test_m1 import (
    servers as servers,  # noqa: PLC0414  (reused fixture: API with in-memory files + web dev server)
)
from test_m3_flow import KEY_PREFIX, publish, seed, start, student_page, submit
from test_m3_room import api

SHOTS = os.environ.get("COMMENT_SHOTS")  # a folder to save screenshots into, when set
NOTE = "Để ý từ <img src=x onerror=\"document.title='hacked'\"> all.\nTìm ngoại lệ trước."
WIDTHS = [("desktop", 1280, 900), ("tablet", 900, 900), ("phone", 390, 844)]


@pytest.fixture(scope="module")
def browser(servers: None) -> Any:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


def shot(page: Page, name: str) -> None:
    """The page must fit every width without scrolling sideways. Saves pictures when asked."""
    for language in ("English", "Tiếng Việt") if SHOTS else ("Tiếng Việt",):
        if SHOTS:
            page.get_by_role("button", name=language, exact=True).first.click()
        for label, width, height in WIDTHS:
            page.set_viewport_size({"width": width, "height": height})
            if SHOTS:
                page.wait_for_timeout(1000)  # let the entrance animation finish
                file = f"{name}-{language[:2]}-{label}.png"
                page.screenshot(path=str(Path(SHOTS) / file), full_page=True)
            assert page.evaluate("document.body.scrollWidth") <= width, f"{name} {label}"
    page.set_viewport_size({"width": 1280, "height": 720})


def card(page: Page, number: int) -> Any:
    return page.get_by_role("article").filter(has=page.get_by_text(f"Câu {number}", exact=True))


def write(page: Page, number: int, text: str) -> None:
    card(page, number).get_by_role("button", name="Viết nhận xét").click()
    card(page, number).get_by_label(f"Nhận xét câu {number}", exact=True).fill(text)
    card(page, number).get_by_role("button", name="Lưu nhận xét").click()
    expect(card(page, number).get_by_text("Đã lưu", exact=True)).to_be_visible()


def explained(route: Route) -> None:
    """PDF tests have no question text, so no AI explanation: add one to see where it stands."""
    body = route.fetch().json()
    for i in body["items"]:
        i["prompt"] = "Which word fills the gap?"
        i["explanation"] = {"correct": "AI-WHY", "chosen": None if i["correct"] else "AI-CHOSEN"}
        i["explanationState"] = "ready"
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


@pytest.mark.e2e
def test_teacher_comments_and_the_student_reads_them_at_the_question(browser: Browser) -> None:
    emails = ["note-a@test.local", "note-b@test.local"]
    teacher, class_id = seed(browser, "note-teacher@test.local", emails)
    publish(teacher, class_id, sizes=[5, 5, 5], test_type="course", minutes=30)
    student, other = student_page(browser, emails[0]), student_page(browser, emails[1])
    attempt = start(student)
    submit(student, attempt, correct=12, wrong=2)  # 13 and 14 wrong, 15 blank

    # Not released yet: the classmate has not handed in.
    assignment = api(teacher, "GET", "/api/assignments")[0]["id"]
    teacher.goto(f"{WEB_URL}/assignments/{assignment}?tab=students")
    shot(teacher, "1-entry")
    teacher.get_by_role("link", name="Nhận xét bài này").click()
    expect(teacher).to_have_url(re.compile(f"/assignments/{assignment}/attempts/{attempt}"))
    name = api(teacher, "GET", f"/api/attempts/{attempt}/review")["student"]["name"]
    expect(teacher.get_by_role("heading", level=1, name=name)).to_be_visible()
    expect(teacher.get_by_text("12/15")).to_be_visible()
    expect(teacher.get_by_text("Kết quả chưa công bố")).to_be_visible()
    expect(card(teacher, 12)).to_have_count(0)  # opens on the wrong and blank ones

    # A failed save keeps the text, also after looking at another filter.
    url = "**/comments/13"
    teacher.route(url, lambda r: r.fulfill(status=500, json={"error": "internal_error"}))
    card(teacher, 13).get_by_role("button", name="Viết nhận xét").click()
    box = card(teacher, 13).get_by_label("Nhận xét câu 13", exact=True)
    expect(box).to_be_focused()
    save = card(teacher, 13).get_by_role("button", name="Lưu nhận xét")
    box.fill("  \n ")
    expect(save).to_be_disabled()
    box.fill("x" * 2036)
    expect(card(teacher, 13).get_by_text("Dài quá 36 ký tự. Rút ngắn lại để lưu.")).to_be_visible()
    expect(save).to_be_disabled()
    box.fill(NOTE)
    save.click()
    expect(card(teacher, 13).get_by_role("alert")).to_contain_text("Chưa lưu được nhận xét")
    expect(box).to_have_value(NOTE)
    shot(teacher, "3-failed")
    teacher.get_by_role("button", name=re.compile("^Bỏ trống")).click()
    expect(card(teacher, 13)).to_have_count(0)
    teacher.get_by_role("button", name=re.compile("^Sai")).click()
    expect(box).to_have_value(NOTE)
    teacher.unroute(url)
    card(teacher, 13).get_by_role("button", name=re.compile("^(Thử lại|Lưu nhận xét)$")).click()
    expect(card(teacher, 13).get_by_text("Đã lưu", exact=True)).to_be_visible()
    write(teacher, 15, "Chừa hai phút cuối cho câu trống.")

    pending = api(student, "GET", f"/api/attempts/{attempt}/result")
    assert set(pending) == {"released", "status", "expectedAt", "testTitle", "submittedAt"}
    student.goto(f"{WEB_URL}/results/{attempt}")
    expect(student.get_by_role("heading", name="Đã nộp bài")).to_be_visible()
    assert "nhận xét" not in student.locator("main").inner_text().lower()

    # Released. A right answer on the second page gets a comment too.
    submit(other, start(other), correct=1)
    teacher.route("**/review", explained)
    teacher.reload()
    expect(teacher.get_by_text("Kết quả đã công bố")).to_be_visible()
    expect(card(teacher, 13).locator(".fb-text")).to_have_text(NOTE, use_inner_text=True)
    teacher.get_by_role("button", name=re.compile("^Tất cả")).click()
    teacher.get_by_role("button", name="Câu 11–15").click()
    write(teacher, 12, "Tìm từ đồng nghĩa tốt lắm.")
    shot(teacher, "2-grade")

    student.reload()
    pane = student.get_by_role("region", name="Nhận xét của giáo viên")
    expect(pane.get_by_role("listitem")).to_have_count(3)
    for _, width, height in WIDTHS:
        student.set_viewport_size({"width": width, "height": height})
        columns = student.locator(".res-review").evaluate("e => getComputedStyle(e).gridTemplateColumns")
        assert len(columns.split()) == 1, width
    shot(student, "7-result")
    student.route("**/review", explained)
    pane.get_by_role("link", name=re.compile("Câu 12")).click()
    expect(student).to_have_url(re.compile(rf"/results/{attempt}/review\?q=12$"))
    expect(card(student, 12)).to_be_in_viewport()
    expect(card(student, 12)).to_contain_text("Tìm từ đồng nghĩa tốt lắm.")
    # The teacher's words stand above the AI's, each with its own label.
    text = card(student, 13).inner_text()
    assert text.index("Nhận xét của giáo viên") < text.index("Tìm ngoại lệ trước.") < text.index("AI-WHY")
    expect(card(student, 13).locator(".fb-text")).to_have_text(NOTE, use_inner_text=True)
    expect(card(student, 13).locator("img")).to_have_count(0)
    assert student.title() != "hacked"
    expect(card(student, 14)).not_to_contain_text("Nhận xét của giáo viên")
    shot(student, "6-review")
    student.goto(f"{WEB_URL}/results/{attempt}/review?q=99")  # not a question: the page opens as usual
    expect(card(student, 13)).to_be_visible()
    expect(card(student, 12)).to_have_count(0)

    # Edit and delete after release.
    card(teacher, 13).get_by_role("button", name="Sửa nhận xét câu 13").click()
    card(teacher, 13).get_by_label("Nhận xét câu 13", exact=True).fill("Bản sửa.")
    shot(teacher, "3-editing")
    card(teacher, 13).get_by_role("button", name="Lưu nhận xét").click()
    expect(card(teacher, 13).get_by_text("Đã lưu", exact=True)).to_be_visible()
    for n in (12, 15):
        card(teacher, n).get_by_role("button", name=f"Xóa nhận xét câu {n}").click()
        dialog = teacher.get_by_role("dialog", name=f"Xóa nhận xét câu {n}?")
        if n == 12:
            shot_dialog(teacher)
        dialog.get_by_role("button", name="Xóa nhận xét").click()
        expect(card(teacher, n).get_by_role("button", name="Viết nhận xét")).to_be_visible()
    student.goto(f"{WEB_URL}/results/{attempt}")
    expect(pane.get_by_role("listitem")).to_have_count(1)
    expect(pane).to_contain_text("Bản sửa.")
    card(teacher, 13).get_by_role("button", name="Xóa nhận xét câu 13").click()
    teacher.get_by_role("dialog").get_by_role("button", name="Xóa nhận xét").click()
    expect(card(teacher, 13).get_by_role("button", name="Viết nhận xét")).to_be_visible()
    student.reload()
    expect(student.get_by_role("heading", name="Chữa bài với agent")).to_be_visible()
    expect(pane).to_have_count(0)
    shot(student, "7-result-none")

    teacher.get_by_role("link", name="Về thống kê").click()
    expect(teacher.get_by_role("link", name="Nhận xét bài này")).to_be_visible()
    expect(teacher.get_by_role("heading", level=2, name=name, exact=True)).to_be_visible()


def shot_dialog(page: Page, name: str = "3-delete") -> None:
    if SHOTS:
        for label, width, height in WIDTHS:
            page.set_viewport_size({"width": width, "height": height})
            page.wait_for_timeout(800)
            page.screenshot(path=str(Path(SHOTS) / f"{name}-{label}.png"))
        page.set_viewport_size({"width": 1280, "height": 720})


@pytest.mark.e2e
def test_key_history_opens_the_very_attempt_it_lists(browser: Browser) -> None:
    teacher, class_id = seed(browser, "hist-teacher@test.local", ["hist-student@test.local"])
    publish(teacher, class_id, sizes=[5, 5], test_type="course", minutes=30, max_attempts=2, mode="practice")
    student = student_page(browser, "hist-student@test.local")
    first = start(student)
    submit(student, first, correct=4, wrong=1)
    second = start(student)
    submit(student, second, correct=2, wrong=8)
    test_id = api(teacher, "GET", "/api/tests")[0]["id"]
    body = {"baseVersion": 1, "items": [{"number": 5, "answers": [f"{KEY_PREFIX}5", "x"]}]}
    api(teacher, "POST", f"/api/tests/{test_id}/key/corrections", body)
    teacher.goto(f"{WEB_URL}/tests/{test_id}/key?view=history")
    shot(teacher, "h-history")
    for nth, attempt, score in ((1, first, "5/10"), (2, second, "3/10")):
        teacher.goto(f"{WEB_URL}/tests/{test_id}/key?view=history")
        row = teacher.get_by_role("row").filter(has_text=f"Lần {nth}")
        row.get_by_role("link", name=re.compile("^Xem bài")).click()
        expect(teacher).to_have_url(re.compile(f"/attempts/{attempt}$"))
        expect(teacher.get_by_text(score)).to_be_visible()


@pytest.mark.e2e
def test_saving_survives_a_filter_change_and_unsaved_text_is_not_lost_silently(browser: Browser) -> None:
    teacher, class_id = seed(browser, "slow-teacher@test.local", ["slow-student@test.local"])
    publish(teacher, class_id, sizes=[5, 5], test_type="course", minutes=30)
    student = student_page(browser, "slow-student@test.local")
    attempt = start(student)
    submit(student, attempt, correct=7, wrong=1)  # 8 wrong, 9 and 10 blank
    assignment = api(teacher, "GET", "/api/assignments")[0]["id"]
    teacher.goto(f"{WEB_URL}/assignments/{assignment}?tab=students")
    teacher.get_by_role("link", name="Nhận xét bài này").click()

    held: list[Route] = []
    teacher.route("**/comments/*", lambda r: held.append(r))
    box = card(teacher, 8).get_by_label("Nhận xét câu 8", exact=True)

    def show(name: str) -> None:
        teacher.get_by_role("button", name=re.compile(f"^{name}")).click()
        expect(card(teacher, 8)).to_have_count(0 if name == "Bỏ trống" else 1)

    def send(count: int, button: str) -> None:
        with teacher.expect_request("**/comments/*"):
            card(teacher, 8).get_by_role("button", name=button).click()
        teacher.wait_for_timeout(100)
        assert len(held) == count

    # The save fails while its card is out of sight: the error is there on return.
    card(teacher, 8).get_by_role("button", name="Viết nhận xét").click()
    box.fill("Đọc lại đoạn hai.")
    send(1, "Lưu nhận xét")
    show("Bỏ trống")
    # A save of another question at the same time keeps its own outcome.
    card(teacher, 9).get_by_role("button", name="Viết nhận xét").click()
    card(teacher, 9).get_by_label("Nhận xét câu 9", exact=True).fill("Đừng bỏ trống.")
    with teacher.expect_response("**/comments/9"):
        card(teacher, 9).get_by_role("button", name="Lưu nhận xét").click()
        teacher.wait_for_timeout(100)
        held[1].continue_()
    expect(card(teacher, 9).get_by_text("Đã lưu", exact=True)).to_be_visible()
    edit = card(teacher, 9).get_by_role("button", name="Sửa nhận xét câu 9")
    expect(edit).to_be_focused()
    edit.click()
    card(teacher, 9).get_by_role("button", name="Hủy").click()
    expect(edit).to_be_focused()
    with teacher.expect_response("**/comments/8"):
        held[0].fulfill(status=500, json={"error": "internal_error"})
    show("Sai")
    expect(card(teacher, 8).get_by_role("alert")).to_contain_text("Chưa lưu được nhận xét")
    expect(box).to_have_value("Đọc lại đoạn hai.")

    # Still saving on return: the box stays locked, so no newer text can be typed and then erased.
    send(3, "Thử lại")
    show("Bỏ trống")
    show("Sai")
    expect(box).to_be_disabled()
    expect(card(teacher, 8).get_by_role("button", name="Đang lưu…")).to_be_disabled()
    held[2].continue_()
    expect(card(teacher, 8).get_by_text("Đã lưu", exact=True)).to_be_visible()

    # A delete that fails out of sight is reported too.
    card(teacher, 8).get_by_role("button", name="Xóa nhận xét câu 8").click()
    with teacher.expect_request("**/comments/8"):
        teacher.get_by_role("dialog").get_by_role("button", name="Xóa nhận xét").click()
    teacher.wait_for_timeout(100)
    show("Bỏ trống")
    with teacher.expect_response("**/comments/8"):
        held[3].fulfill(status=500, json={"error": "internal_error"})
    show("Sai")
    expect(card(teacher, 8).get_by_role("alert")).to_contain_text("Chưa xóa được nhận xét")

    # Leaving with unsaved text asks first (#86).
    grade_url = teacher.url
    card(teacher, 8).get_by_role("button", name="Sửa nhận xét câu 8").click()
    box.fill("Bản mới chưa lưu.")
    leave = teacher.get_by_role("link", name="Về thống kê")
    dialog = teacher.get_by_role("dialog", name="Rời trang khi chưa lưu nhận xét?")
    for _ in range(2):  # asks again after a cancel
        leave.click()
        dialog.get_by_role("button", name="Hủy").click()
        expect(dialog).to_have_count(0)
        expect(teacher).to_have_url(grade_url)
        expect(box).to_have_value("Bản mới chưa lưu.")
    teacher.get_by_role("button", name="English", exact=True).first.click()  # the question stays closed
    teacher.get_by_role("button", name="Tiếng Việt", exact=True).first.click()
    box.press_sequentially("!")
    expect(teacher.get_by_role("dialog")).to_have_count(0)
    prompts: list[str] = []
    teacher.once("dialog", lambda d: (prompts.append(d.type), d.accept()))
    teacher.reload()
    assert prompts == ["beforeunload"]
    expect(card(teacher, 8).locator(".fb-text")).to_have_text("Đọc lại đoạn hai.")
    card(teacher, 8).get_by_role("button", name="Sửa nhận xét câu 8").click()
    box.fill("Bỏ bản này.")
    leave.click()
    dialog.get_by_role("button", name="Rời trang").click()
    expect(teacher.get_by_role("link", name="Nhận xét bài này")).to_be_visible()

    # Nothing unsaved: no question asked, even with the box open.
    teacher.get_by_role("link", name="Nhận xét bài này").click()
    card(teacher, 8).get_by_role("button", name="Sửa nhận xét câu 8").click()
    leave.click()
    expect(teacher.get_by_role("link", name="Nhận xét bài này")).to_be_visible()


def two_attempts(browser: Browser, name: str) -> tuple[Page, str, str]:
    """The teacher on the statistics page, and attempts A (7/10) and B (6/10), both with question 8 wrong."""
    emails = [f"{name}-a@test.local", f"{name}-b@test.local"]
    teacher, class_id = seed(browser, f"{name}-teacher@test.local", emails)
    publish(teacher, class_id, sizes=[5, 5], test_type="course", minutes=30)
    attempts = []
    for email, correct in zip(emails, (7, 6), strict=True):
        student = student_page(browser, email)
        attempts.append(start(student))
        submit(student, attempts[-1], correct=correct, wrong=2)
    assignment = api(teacher, "GET", "/api/assignments")[0]["id"]
    teacher.goto(f"{WEB_URL}/assignments/{assignment}?tab=students")
    return teacher, attempts[0], attempts[1]


def open_attempt(page: Page, score: str) -> None:
    page.get_by_role("group", name="Chọn học viên").get_by_role("button", name=score).click()
    page.get_by_role("link", name="Nhận xét bài này").click()
    expect(page.locator(".rev-score")).to_contain_text(score)


def type_draft(page: Page, text: str) -> Any:
    card(page, 8).get_by_role("button", name=re.compile("^(Viết|Sửa) nhận xét")).click()
    box = card(page, 8).get_by_label("Nhận xét câu 8", exact=True)
    box.fill(text)
    return box


@pytest.mark.e2e
def test_text_and_save_state_never_cross_attempts(browser: Browser) -> None:
    teacher, a, b = two_attempts(browser, "cross")
    dialog = teacher.get_by_role("dialog", name="Rời trang khi chưa lưu nhận xét?")
    errors: list[str] = []
    teacher.on("pageerror", lambda e: errors.append(str(e)))
    open_attempt(teacher, "7/10")
    teacher.get_by_role("link", name="Về thống kê").click()
    open_attempt(teacher, "6/10")

    # Back asks first, and staying keeps the text.
    box = type_draft(teacher, "Chỉ dành cho B.")
    teacher.evaluate("history.back()")
    dialog.get_by_role("button", name="Hủy").click()
    expect(dialog).to_have_count(0)
    expect(teacher).to_have_url(re.compile(f"/attempts/{b}"))
    expect(box).to_have_value("Chỉ dành cho B.")

    # Straight from B to A: B's text does not follow. A double click leaves once (#88).
    teacher.evaluate("history.go(-2)")
    dialog.get_by_role("button", name="Rời trang").dblclick()
    expect(teacher).to_have_url(re.compile(f"/attempts/{a}"))
    expect(teacher.locator(".rev-score")).to_contain_text("7/10")
    expect(card(teacher, 8).get_by_role("button", name="Viết nhận xét")).to_be_visible()
    expect(card(teacher, 8).get_by_role("textbox")).to_have_count(0)

    # A save for A that ends while B is open lands on A only.
    held: list[Route] = []
    teacher.route("**/comments/*", lambda r: held.append(r))
    type_draft(teacher, "Chỉ dành cho A.")
    with teacher.expect_request("**/comments/8"):
        card(teacher, 8).get_by_role("button", name="Lưu nhận xét").click()
    teacher.evaluate("history.go(2)")
    expect(dialog).to_contain_text("Đang lưu")
    dialog.get_by_role("button", name="Rời trang").click()
    expect(teacher.locator(".rev-score")).to_contain_text("6/10")
    with teacher.expect_response("**/comments/8"):
        held[0].continue_()
    teacher.wait_for_timeout(200)
    expect(card(teacher, 8).get_by_role("button", name="Viết nhận xét")).to_be_visible()
    expect(card(teacher, 8).get_by_text("Đã lưu", exact=True)).to_have_count(0)
    teacher.evaluate("history.go(-2)")
    expect(teacher.locator(".rev-score")).to_contain_text("7/10")
    expect(card(teacher, 8).locator(".fb-text")).to_have_text("Chỉ dành cho A.")
    for attempt, text in ((a, "Chỉ dành cho A."), (b, None)):
        items = api(teacher, "GET", f"/api/attempts/{attempt}/review")["items"]
        assert [i["comment"] and i["comment"]["text"] for i in items if i["number"] == 8] == [text]

    # A delete still on its way asks too: its failure would go unseen.
    card(teacher, 8).get_by_role("button", name="Xóa nhận xét câu 8").click()
    with teacher.expect_request("**/comments/8"):
        teacher.get_by_role("dialog").get_by_role("button", name="Xóa nhận xét").click()
    teacher.get_by_role("link", name="Về thống kê").click()
    expect(dialog).to_contain_text("Đang lưu")
    dialog.get_by_role("button", name="Hủy").click()
    held[1].fulfill(status=500, json={"error": "internal_error"})
    expect(card(teacher, 8).get_by_role("alert")).to_contain_text("Chưa xóa được nhận xét")
    assert errors == []


@pytest.mark.e2e
def test_signing_out_asks_before_the_session_ends(browser: Browser) -> None:
    teacher, a, _b = two_attempts(browser, "out")
    dialog = teacher.get_by_role("dialog", name="Rời trang khi chưa lưu nhận xét?")
    logouts: list[str] = []
    prompts: list[str] = []
    teacher.on("request", lambda r: logouts.append(r.url) if r.url.endswith("/auth/logout") else None)
    teacher.on("dialog", lambda d: (prompts.append(d.type), d.dismiss()))
    open_attempt(teacher, "7/10")
    box = type_draft(teacher, "Chưa lưu.")

    def sign_out() -> None:
        teacher.locator(".top-user").click()
        teacher.get_by_role("menuitem", name="Đăng xuất").click()

    # Staying keeps the text, the page and the session.
    sign_out()
    dialog.get_by_role("button", name="Hủy").click()
    expect(dialog).to_have_count(0)
    expect(teacher).to_have_url(re.compile(f"/attempts/{a}"))
    expect(box).to_have_value("Chưa lưu.")
    assert logouts == []

    # A dropped connection that comes back must not replace the page.
    teacher.route("**/api/me", lambda r: r.fulfill(status=500, json={"error": "internal_error"}))
    teacher.context.set_offline(True)
    teacher.context.set_offline(False)
    teacher.wait_for_timeout(500)
    expect(box).to_have_value("Chưa lưu.")
    teacher.unroute("**/api/me")

    # Signing out during a save: staying lets it finish.
    held: list[Route] = []
    teacher.route("**/comments/*", lambda r: held.append(r))
    with teacher.expect_request("**/comments/8"):
        card(teacher, 8).get_by_role("button", name="Lưu nhận xét").click()
    sign_out()
    expect(dialog).to_contain_text("Đang lưu")
    dialog.get_by_role("button", name="Hủy").click()
    held[0].continue_()
    expect(card(teacher, 8).get_by_text("Đã lưu", exact=True)).to_be_visible()
    teacher.unroute("**/comments/*")

    # The server saved but the answer got lost: cancelling shows what the student really sees.
    box = type_draft(teacher, "Đã tới máy chủ.")
    teacher.route("**/comments/*", lambda r: (r.fetch(), r.abort()))
    card(teacher, 8).get_by_role("button", name="Lưu nhận xét").click()
    expect(card(teacher, 8).get_by_role("alert")).to_contain_text("Chưa lưu được nhận xét")
    card(teacher, 8).get_by_role("button", name="Hủy").click()
    expect(card(teacher, 8).locator(".fb-text")).to_have_text("Đã tới máy chủ.")

    # Leaving signs out, with one question only.
    type_draft(teacher, "Bỏ đi.")
    sign_out()
    dialog.get_by_role("button", name="Rời trang").click()
    expect(teacher).to_have_url(f"{WEB_URL}/login")
    assert prompts == []
    assert teacher.request.get(f"{WEB_URL}/api/me").status == 401
    # Going back after signing in again does not sign out a second time.
    login(teacher, "out-teacher@test.local", PASSWORD)
    expect(teacher.get_by_role("heading", name="Lớp học")).to_be_visible()
    teacher.evaluate("history.back()")
    teacher.wait_for_timeout(500)
    assert teacher.request.get(f"{WEB_URL}/api/me").status == 200


@pytest.mark.e2e
def test_signing_out_with_nothing_unsaved_asks_nothing(browser: Browser) -> None:
    teacher, _class = seed(browser, "plain-teacher@test.local", ["plain-student@test.local"])
    teacher.route("**/api/auth/logout", lambda r: r.fulfill(status=500, json={"error": "internal_error"}))
    for _ in range(2):  # the first try fails and the teacher tries again from the same page
        expect(teacher.get_by_role("heading", name="Lớp học")).to_be_visible()
        teacher.locator(".top-user").click()
        with teacher.expect_response("**/api/auth/logout"):
            teacher.get_by_role("menuitem", name="Đăng xuất").click()
        teacher.unroute("**/api/auth/logout")
    expect(teacher).to_have_url(f"{WEB_URL}/login")


def press_sign_out(page: Page) -> None:
    page.locator(".top-user").click()
    page.get_by_role("menuitem", name="Đăng xuất").click()


def count_logouts(page: Page) -> list[str]:
    sent: list[str] = []
    page.on("request", lambda r: sent.append(r.url) if r.url.endswith("/auth/logout") else None)
    return sent


@pytest.mark.e2e
def test_a_failed_sign_out_is_shown_and_never_sent_again_by_itself(browser: Browser) -> None:
    teacher, a, _b = two_attempts(browser, "fail")
    sent = count_logouts(teacher)
    failed = teacher.get_by_role("alert").filter(has_text="Chưa đăng xuất được")
    heading = teacher.get_by_role("heading", name="Lớp học", exact=True)
    open_attempt(teacher, "7/10")

    # The whole server fails, so checking who is signed in fails with it.
    teacher.route("**/api/auth/logout", lambda r: r.fulfill(status=500, json={"error": "internal_error"}))
    teacher.route("**/api/me", lambda r: r.fulfill(status=500, json={"error": "internal_error"}))
    press_sign_out(teacher)
    expect(failed).to_contain_text("bấm Đăng xuất lần nữa")
    teacher.wait_for_timeout(500)
    expect(failed).to_be_visible()
    expect(heading).to_be_visible()
    assert len(sent) == 1
    teacher.unroute("**/api/me")
    teacher.unroute("**/api/auth/logout")
    shot(teacher, "sign-out-failed")

    # Back, Forward, a reload and the home page: none signs out. The message goes away with the page.
    teacher.evaluate("history.back()")
    expect(teacher).to_have_url(re.compile(f"/attempts/{a}"))
    expect(card(teacher, 8)).to_be_visible()
    expect(failed).to_have_count(0)
    teacher.evaluate("history.forward()")
    expect(heading).to_be_visible()
    teacher.reload()
    expect(heading).to_be_visible()
    teacher.goto(WEB_URL)
    expect(heading).to_be_visible()
    teacher.wait_for_timeout(500)
    assert len(sent) == 1
    assert teacher.request.get(f"{WEB_URL}/api/me").status == 200

    # Pressing it again works, and one request is enough.
    press_sign_out(teacher)
    expect(teacher).to_have_url(f"{WEB_URL}/login")
    assert len(sent) == 2
    assert teacher.request.get(f"{WEB_URL}/api/me").status == 401


@pytest.mark.e2e
def test_an_offline_sign_out_fails_at_once_and_is_not_sent_on_reconnect(browser: Browser) -> None:
    teacher, a, _b = two_attempts(browser, "offline")
    sent = count_logouts(teacher)
    failed = teacher.get_by_role("alert").filter(has_text="Chưa đăng xuất được")
    open_attempt(teacher, "7/10")
    teacher.context.set_offline(True)
    press_sign_out(teacher)
    expect(failed).to_contain_text("kiểm tra mạng")
    before = len(sent)
    assert before <= 1

    teacher.evaluate("history.back()")
    expect(teacher).to_have_url(re.compile(f"/attempts/{a}"))
    box = type_draft(teacher, "Viết lúc mất mạng.")
    teacher.context.set_offline(False)
    teacher.wait_for_timeout(1000)
    expect(box).to_have_value("Viết lúc mất mạng.")
    assert len(sent) == before
    assert teacher.request.get(f"{WEB_URL}/api/me").status == 200


@pytest.mark.e2e
def test_going_back_during_a_sign_out_keeps_the_page_closed_until_it_fails(browser: Browser) -> None:
    teacher, a, _b = two_attempts(browser, "pending")
    sent = count_logouts(teacher)
    failed = teacher.get_by_role("alert").filter(has_text="Chưa đăng xuất được")
    open_attempt(teacher, "7/10")
    held: list[Route] = []
    teacher.route("**/api/auth/logout", lambda r: held.append(r))
    with teacher.expect_request("**/api/auth/logout"):
        press_sign_out(teacher)

    # The session may end any moment: nothing to type into until the answer comes.
    teacher.evaluate("history.back()")
    expect(teacher).to_have_url(re.compile(f"/attempts/{a}"))
    teacher.wait_for_timeout(500)
    expect(teacher.get_by_text("Đang tải…")).to_be_visible()
    expect(card(teacher, 8)).to_have_count(0)

    held[0].fulfill(status=500, json={"error": "internal_error"})
    expect(failed).to_be_visible()
    expect(card(teacher, 8)).to_be_visible()
    assert len(sent) == 1
    assert teacher.request.get(f"{WEB_URL}/api/me").status == 200


@pytest.mark.e2e
def test_every_role_signs_out_with_one_request(browser: Browser) -> None:
    teacher, _class = seed(browser, "roles-teacher@test.local", ["roles-student@test.local"])
    admin = browser.new_context().new_page()
    login(admin, "admin@test.local", "admin-password-123")
    for page in (admin, teacher, student_page(browser, "roles-student@test.local")):
        sent = count_logouts(page)
        press_sign_out(page)
        expect(page).to_have_url(f"{WEB_URL}/login")
        assert len(sent) == 1
        assert page.request.get(f"{WEB_URL}/api/me").status == 401
