"""#208 and #215 in a real browser: a key "iv" for "iv. …" and "A" for "A fish". All content is invented."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright
from test_m1 import PASSWORD, WEB_URL, complete_setup, login
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api, enter_room
from test_manual_flow import expect_saved, new_test, options, shot, teacher_page

HEADINGS = ["A late start", "Losing the way", "A new idea", "Problems with keeping time"]


def take(
    browser: Browser, teacher: Page, class_id: str, tid: str, student: str, picks: list[str], score: str
) -> Page:
    """Assign the test, pick from the lists in the exam room, submit, and see the score."""
    now = datetime.now(UTC)
    api(teacher, "POST", "/api/assignments", {
        "testId": tid, "classId": class_id, "opensAt": (now - timedelta(hours=1)).isoformat(),
        "dueAt": (now + timedelta(hours=6)).isoformat(), "maxAttempts": 1, "mode": "exam",
        "releasePolicy": "after_submit"}, 201)  # fmt: skip

    page = browser.new_context().new_page()
    login(page, student, PASSWORD)
    complete_setup(page, "student")
    page.goto(f"{WEB_URL}/assignments")
    enter_room(page)
    for n, pick in enumerate(picks, 1):
        page.locator(f"#exam-q{n}").select_option(pick)
    expect(page.get_by_role("status").first).to_contain_text("Đã lưu lúc")
    page.get_by_role("button", name="Nộp bài").first.click()
    page.get_by_role("alertdialog").get_by_role("button", name="Nộp bài").click()
    expect(page).to_have_url(re.compile(r"/results/"))
    expect(page.get_by_text(re.compile(rf"\b{score}\b")).first).to_be_visible()
    return page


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

        missing = teacher.get_by_text("Đáp án của câu chọn từ danh sách")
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
        picks = ["iv. Problems with keeping time", "i. A late start"]  # right, wrong
        page = take(browser, teacher, class_id, tid, "label-student@test.local", picks, r"1\s*/\s*2")
        shot(page, "2-result")
        browser.close()


@pytest.mark.e2e
def test_a_right_word_from_a_box_counts_when_the_key_is_its_letter(servers: None) -> None:
    kinds = [("summary_completion", "A"), ("summary_completion", "B"), ("note_completion", "C")]

    def save(words: list[str]) -> None:
        gaps = [
            {"number": n, "questionType": kind, "wordLimit": 1, "prompt": f"Gap {n} ___.",
             "options": words, "answers": [key]}
            for n, (kind, key) in enumerate(kinds, 1)
        ]  # fmt: skip
        body = {"sections": [{"title": "Passage 1", "body": "It rains on the fish.", "questions": gaps}]}
        api(teacher, "PUT", f"/api/tests/{tid}/structure", body)
        items = [{"number": g["number"], "answers": g["answers"]} for g in gaps]
        api(teacher, "POST", f"/api/tests/{tid}/key/review", {"items": items})
        teacher.goto(f"{WEB_URL}/tests/{tid}/publish")

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        teacher, class_id = teacher_page(browser, "box-teacher@test.local", ["box-student@test.local"])
        tid = new_test(teacher, "Tự soạn", "Đề hộp từ")
        missing = teacher.get_by_text("Đáp án của câu chọn từ danh sách")
        publish = teacher.get_by_role("button", name="Xuất bản đề")
        save(["fish", "rain", "deep sea"])
        expect(missing).to_be_visible()  # the words have no letter
        expect(publish).to_be_disabled()
        shot(teacher, "3-box-key-is-no-option")
        save(["A fish", "B rain", "C deep sea"])
        expect(publish).to_be_enabled()
        # The editor shows no box for notes. Saving there must not turn the question into a written one.
        teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
        teacher.get_by_role("group", name="Câu hỏi 1").get_by_label("Đề câu hỏi").fill("They keep ___.")
        expect_saved(teacher)
        [section] = api(teacher, "GET", f"/api/tests/{tid}")["sections"]
        assert section["questions"][0]["prompt"] == "They keep ___."
        assert [q["options"] for q in section["questions"]] == [["A fish", "B rain", "C deep sea"]] * 3
        teacher.goto(f"{WEB_URL}/tests/{tid}/publish")
        expect(publish).to_be_enabled()
        expect(missing).to_have_count(0)
        publish.click()
        expect(teacher.get_by_text("Đề đã xuất bản")).to_be_visible()
        picks = ["A fish", "A fish", "C deep sea"]  # right, wrong, right
        page = take(browser, teacher, class_id, tid, "box-student@test.local", picks, r"2\s*/\s*3")
        shot(page, "4-box-result")
        browser.close()
