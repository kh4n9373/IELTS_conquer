"""A teacher corrects a published key and the student sees the new score. All names are invented."""

import os
import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright
from test_m1 import WEB_URL
from test_m1 import (
    servers as servers,  # noqa: PLC0414  (reused fixture: API with in-memory files + web dev server)
)
from test_m3_flow import COURSE_SIZES, IELTS_SIZES, KEY_PREFIX, publish, seed, start, student_page, submit
from test_m3_room import api

SHOTS = os.environ.get("KEY_SHOTS")  # a folder to save screenshots into, when set


@pytest.fixture(scope="module")
def browser(servers: None) -> Any:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


def shot(page: Page, name: str) -> None:
    """The page must fit a phone without scrolling sideways. Saves desktop and phone pictures when asked."""
    for label, width, height in (("desktop", 1280, 900), ("phone", 390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        if SHOTS:
            page.wait_for_timeout(1200)  # let the entrance animation finish
            page.screenshot(path=str(Path(SHOTS) / f"{name}-{label}.png"))
        # The body, not the root: the root clips its overflow, so it always reports a perfect fit.
        assert page.evaluate("document.body.scrollWidth") <= width, f"{name} {label}"
    page.set_viewport_size({"width": 1280, "height": 720})


def open_key(teacher: Page) -> str:
    test_id = str(api(teacher, "GET", "/api/tests")[0]["id"])
    teacher.goto(f"{WEB_URL}/tests/{test_id}/key")
    return test_id


@pytest.mark.e2e
def test_teacher_corrects_a_key_and_the_student_sees_the_new_score(browser: Browser) -> None:
    teacher, class_id = seed(browser, "fix-teacher@test.local", ["fix-student@test.local"])
    publish(teacher, class_id, sizes=IELTS_SIZES, test_type="ielts_standard", minutes=60)
    student = student_page(browser, "fix-student@test.local")
    attempt = start(student)
    submit(student, attempt, correct=25, wrong=15)  # answers "x" to questions 26 to 40
    student.goto(f"{WEB_URL}/results/{attempt}")
    expect(student.get_by_text("25/40", exact=True)).to_be_visible()
    expect(student.get_by_text("Điểm đã cập nhật")).to_have_count(0)

    open_key(teacher)
    expect(teacher.get_by_text("40 câu · 1 bài đã nộp")).to_be_visible()
    shot(teacher, "1-view")
    teacher.get_by_role("link", name=re.compile("^Lịch sử sửa")).click()
    expect(teacher.get_by_text("Chưa sửa đáp án lần nào")).to_be_visible()
    shot(teacher, "6-empty")
    teacher.get_by_role("link", name="Đáp án đang dùng").click()

    teacher.get_by_role("button", name="Sửa đáp án").click()
    save = teacher.get_by_role("button", name="Lưu và chấm lại", exact=True)
    expect(save).to_be_disabled()
    teacher.get_by_label("Đáp án mới câu 30", exact=True).fill(f"{KEY_PREFIX}30; x")
    teacher.get_by_label("Đáp án mới câu 31", exact=True).fill(" ; ")
    expect(teacher.get_by_text("Còn 1 câu cần sửa: 31")).to_be_visible()
    expect(teacher.get_by_text("Chưa có đáp án. Nhập ít nhất một cách viết.")).to_be_visible()
    expect(save).to_be_disabled()
    shot(teacher, "2b-error")
    teacher.get_by_role("button", name="Hoàn tác câu 31").click()
    expect(teacher.get_by_label("Đáp án mới câu 31", exact=True)).to_have_value(f"{KEY_PREFIX}31")
    expect(teacher.get_by_text("Đã đổi 1 câu: 30")).to_be_visible()
    save.click()
    dialog = teacher.get_by_role("dialog", name="Lưu và chấm lại 1 bài?")
    expect(dialog).to_contain_text(f"{KEY_PREFIX}30; x")
    shot(teacher, "3-confirm")
    dialog.get_by_role("button", name="Lưu và chấm lại 1 bài").click()

    expect(teacher.get_by_text("Đã chấm lại 1 bài, 1 bài đổi điểm")).to_be_visible()
    row = teacher.get_by_role("table").get_by_role("row").nth(1)
    expect(row).to_contain_text("25/40 → 26/40")
    expect(row).to_contain_text("+1")
    shot(teacher, "5-history")

    student.reload()
    expect(student.get_by_text("26/40", exact=True)).to_be_visible()
    expect(student.get_by_text(re.compile("^Điểm đã cập nhật ngày"))).to_be_visible()
    shot(student, "7-student")

    # A correction that moves no score says so, and is still in the history.
    teacher.get_by_role("link", name="Đáp án đang dùng").click()
    teacher.get_by_role("button", name="Sửa đáp án").click()
    teacher.get_by_label("Đáp án mới câu 1", exact=True).fill(f"{KEY_PREFIX}1; other")
    teacher.get_by_role("button", name="Lưu và chấm lại", exact=True).click()
    teacher.get_by_role("button", name="Lưu và chấm lại 1 bài").click()
    expect(teacher.get_by_text("Đã chấm lại 1 bài, 0 bài đổi điểm")).to_be_visible()
    expect(teacher.get_by_text("Không có bài nào đổi điểm.")).to_be_visible()
    shot(teacher, "5b-zero")


@pytest.mark.e2e
def test_edits_survive_a_failed_save_and_a_newer_key(browser: Browser) -> None:
    teacher, class_id = seed(browser, "clash-teacher@test.local", ["clash-student@test.local"])
    publish(teacher, class_id, sizes=COURSE_SIZES, test_type="course", minutes=30)
    test_id = open_key(teacher)
    teacher.get_by_role("button", name="Sửa đáp án").click()
    box = teacher.get_by_label("Đáp án mới câu 2", exact=True)
    box.fill("mine")

    url = "**/key/corrections"
    teacher.route(url, lambda r: r.fulfill(status=500, json={"error": {"code": "internal_error"}}))
    teacher.get_by_role("button", name="Lưu và chấm lại", exact=True).click()
    teacher.get_by_role("button", name="Lưu đáp án", exact=True).click()
    expect(teacher.get_by_role("dialog", name="Chưa lưu được")).to_be_visible()
    shot(teacher, "4b-failed")
    teacher.get_by_role("button", name="Quay lại sửa").click()
    expect(box).to_have_value("mine")
    teacher.unroute(url)

    # Another tab saves first.
    body = {"baseVersion": 1, "items": [{"number": 3, "answers": ["theirs"]}]}
    api(teacher, "POST", f"/api/tests/{test_id}/key/corrections", body)
    teacher.get_by_role("button", name="Lưu và chấm lại", exact=True).click()
    teacher.get_by_role("button", name="Lưu đáp án", exact=True).click()
    expect(teacher.get_by_role("dialog", name="Đáp án vừa được sửa ở nơi khác")).to_be_visible()
    shot(teacher, "4c-conflict")
    teacher.get_by_role("button", name="Tải bản mới nhất").click()
    expect(box).to_have_value("mine")
    expect(teacher.get_by_label("Đáp án mới câu 3", exact=True)).to_have_value("theirs")
    expect(teacher.get_by_text("Đã đổi 1 câu: 2")).to_be_visible()
    teacher.get_by_role("button", name="Lưu và chấm lại", exact=True).click()
    teacher.get_by_role("button", name="Lưu đáp án", exact=True).click()
    expect(teacher.get_by_text("Đã lưu đáp án mới. Chưa có bài nào để chấm lại.")).to_be_visible()
    stored = {i["number"]: i["answers"] for i in api(teacher, "GET", f"/api/tests/{test_id}/key")["items"]}
    assert (stored[2], stored[3]) == (["mine"], ["theirs"])
