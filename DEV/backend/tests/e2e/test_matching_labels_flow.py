"""#208 in a real browser: options "iv. …" with the key "iv". All content is invented."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect, sync_playwright
from test_m1 import PASSWORD, WEB_URL, complete_setup, login
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api, enter_room
from test_manual_flow import expect_saved, new_test, options, shot, teacher_page

HEADINGS = ["A late start", "Losing the way", "A new idea", "Problems with keeping time"]


@pytest.mark.e2e
def test_a_right_heading_counts_when_the_key_is_its_numeral(servers: None) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        teacher, class_id = teacher_page(browser, "label-teacher@test.local", ["label-student@test.local"])
        tid = new_test(teacher, "Tự soạn", "Đề nối tiêu đề")
        teacher.get_by_role("button", name="Tạo câu").click()
        for n, right in ((1, "iv"), (2, "ii")):
            teacher.get_by_role("button", name="Thêm câu hỏi").click()
            q = teacher.get_by_role("group", name=f"Câu hỏi {n}")
            if n == 1:  # the second question starts with the same options
                q.get_by_label("Dạng câu hỏi").select_option("matching_headings")
                options(q, *HEADINGS)
            q.get_by_label("Đề câu hỏi").fill(f"Paragraph {n}")
            q.get_by_label(f"Đáp án câu hỏi {n}").fill(right)
        expect_saved(teacher)

        missing = teacher.get_by_text("Đáp án câu nối trùng một lựa chọn")
        teacher.goto(f"{WEB_URL}/tests/{tid}/publish")
        expect(missing).to_be_visible()  # the options have no numeral yet
        expect(teacher.get_by_role("button", name="Xuất bản đề")).to_be_disabled()
        shot(teacher, "1-key-is-no-option")

        teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
        labelled = [
            f"{numeral}. {text}" for numeral, text in zip(("i", "ii", "iii", "iv"), HEADINGS, strict=True)
        ]
        for n in (1, 2):
            options(teacher.get_by_role("group", name=f"Câu hỏi {n}"), *labelled)
        expect_saved(teacher)
        key = api(teacher, "GET", f"/api/tests/{tid}/key")["items"]
        assert [i["answers"] for i in key] == [["iv"], ["ii"]]
        teacher.goto(f"{WEB_URL}/tests/{tid}/publish")
        publish = teacher.get_by_role("button", name="Xuất bản đề")
        expect(publish).to_be_enabled()
        expect(missing).to_have_count(0)
        publish.click()
        expect(teacher.get_by_text("Đề đã xuất bản")).to_be_visible()
        now = datetime.now(UTC)
        api(teacher, "POST", "/api/assignments", {
            "testId": tid, "classId": class_id, "opensAt": (now - timedelta(hours=1)).isoformat(),
            "dueAt": (now + timedelta(hours=6)).isoformat(), "maxAttempts": 1, "mode": "exam",
            "releasePolicy": "after_submit"}, 201)  # fmt: skip

        page = browser.new_context().new_page()
        login(page, "label-student@test.local", PASSWORD)
        complete_setup(page, "student")
        page.goto(f"{WEB_URL}/assignments")
        enter_room(page)
        page.locator("#exam-q1").select_option("iv. Problems with keeping time")  # right
        page.locator("#exam-q2").select_option("i. A late start")  # wrong
        expect(page.get_by_role("status").first).to_contain_text("Đã lưu lúc")
        page.get_by_role("button", name="Nộp bài").first.click()
        page.get_by_role("alertdialog").get_by_role("button", name="Nộp bài").click()
        expect(page).to_have_url(re.compile(r"/results/"))
        expect(page.get_by_text(re.compile(r"\b1\s*/\s*2\b")).first).to_be_visible()
        shot(page, "2-result")
        browser.close()
