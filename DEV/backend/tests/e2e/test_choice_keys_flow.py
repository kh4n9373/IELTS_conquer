"""#217 and #241 in a real browser: a key nobody can be right on blocks publishing and can be fixed."""

import re

import pytest
from playwright.sync_api import expect, sync_playwright
from test_m1 import WEB_URL
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api
from test_manual_flow import expect_saved, new_test, shot, teacher_page

COLOURS = ["red", "blue", "green", "black"]
QUESTIONS = [
    {"number": 1, "questionType": "multiple_choice", "prompt": "One", "options": COLOURS, "answers": ["red"]},
    {"number": 2, "questionType": "multiple_choice_multi", "prompt": "Two", "options": COLOURS,
     "answers": ["A, F"]},
    {"number": 3, "questionType": "summary_completion", "prompt": "They eat ___.",
     "options": ["A fish", "B rain"], "answers": ["A"]},
]  # fmt: skip


@pytest.mark.e2e
def test_keys_that_are_no_choice_are_fixed_on_the_questions_page(servers: None) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        teacher, _ = teacher_page(browser, "choice-teacher@test.local", [])
        tid = new_test(teacher, "Tự soạn", "Đề trắc nghiệm")
        sections = [{"title": "Phần 1", "body": "Text.", "questions": QUESTIONS}]
        api(teacher, "PUT", f"/api/tests/{tid}/structure", {"sections": sections})

        teacher.goto(f"{WEB_URL}/tests/{tid}/publish")
        expect(teacher.get_by_text("trắc nghiệm là chữ cái (A, B…)")).to_be_visible()
        publish = teacher.get_by_role("button", name="Xuất bản đề")
        expect(publish).to_be_disabled()
        shot(teacher, "choice-1-blocked")

        teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
        one, two, three = (teacher.get_by_role("group", name=f"Câu hỏi {n}", exact=True) for n in (1, 2, 3))
        pressed = re.compile("^Chọn . là đáp án đúng$")
        expect(one.get_by_role("button", name=pressed, pressed=True)).to_have_count(0)  # not D, from "red"
        expect(three.get_by_label("Đáp án câu hỏi 3")).to_have_value("A")
        shot(teacher, "choice-2-questions")
        one.get_by_role("button", name="Chọn D là đáp án đúng").click()
        two.get_by_role("button", name="Chọn C là đáp án đúng").click()
        expect_saved(teacher)
        items = api(teacher, "GET", f"/api/tests/{tid}/key")["items"]
        assert [(i["answers"], i["reviewed"]) for i in items] == [
            (["D"], True),
            (["A, C"], True),
            (["A"], True),
        ]
        teacher.goto(f"{WEB_URL}/tests/{tid}/publish")
        expect(publish).to_be_enabled()
        publish.click()
        expect(teacher.get_by_text("Đề đã xuất bản")).to_be_visible()
        browser.close()


@pytest.mark.e2e
def test_letters_split_by_a_semicolon_are_refused_with_the_way_to_type_them(servers: None) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        teacher, _ = teacher_page(browser, "split-teacher@test.local", [])
        tid = new_test(teacher, "Tự soạn", "Đề chọn nhiều đáp án")
        two = [
            {"number": n, "questionType": "multiple_choice_multi", "prompt": f"Q{n}", "options": COLOURS}
            for n in (1, 2)
        ]
        sections = [{"title": "Phần 1", "body": "Text.", "questions": two}]
        api(teacher, "PUT", f"/api/tests/{tid}/structure", {"sections": sections})

        def type_key(number: int, text: str) -> None:
            box = teacher.get_by_label(f"Đáp án câu {number}", exact=True)
            box.fill(text)
            box.blur()
            teacher.get_by_role("button", name=f"Duyệt câu {number}", exact=True).click()

        teacher.goto(f"{WEB_URL}/tests/{tid}/key")
        type_key(1, "A; C")
        type_key(2, "B; D")
        expect(teacher.get_by_text("Đã duyệt 2/2")).to_be_visible()
        teacher.goto(f"{WEB_URL}/tests/{tid}/publish")
        how = "ngăn các chữ cái bằng dấu phẩy (A, C)"
        expect(teacher.get_by_text("các chữ cái ngăn bằng dấu phẩy (A, C)")).to_be_visible()
        publish = teacher.get_by_role("button", name="Xuất bản đề")
        expect(publish).to_be_disabled()
        shot(teacher, "split-1-blocked")

        # Fixed on the key page, and by picking the letters on the Questions step.
        teacher.goto(f"{WEB_URL}/tests/{tid}/key")
        type_key(1, "A, C")
        expect(teacher.get_by_text("Đã duyệt 2/2")).to_be_visible()
        teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
        second = teacher.get_by_role("group", name="Câu hỏi 2", exact=True)
        second.get_by_role("button", name="Chọn D là đáp án đúng").click()
        expect_saved(teacher)
        items = api(teacher, "GET", f"/api/tests/{tid}/key")["items"]
        assert [(i["answers"], i["reviewed"]) for i in items] == [(["A, C"], True), (["B, D"], True)]
        teacher.goto(f"{WEB_URL}/tests/{tid}/publish")
        publish.click()
        expect(teacher.get_by_text("Đề đã xuất bản")).to_be_visible()

        teacher.goto(f"{WEB_URL}/tests/{tid}/key")
        teacher.get_by_role("button", name="Sửa đáp án").click()
        expect(teacher.get_by_text("ngăn các chữ cái bằng dấu phẩy: A, C")).to_be_visible()
        teacher.get_by_label("Đáp án mới câu 1", exact=True).fill("A; D")
        teacher.get_by_role("button", name="Lưu và chấm lại", exact=True).click()
        dialog = teacher.get_by_role("dialog")
        dialog.get_by_role("button", name="Lưu đáp án").click()
        expect(dialog.get_by_role("alert")).to_contain_text(how)
        shot(teacher, "split-2-correction")
        dialog.get_by_role("button", name="Quay lại").click()
        teacher.get_by_label("Đáp án mới câu 1", exact=True).fill("A, D")
        teacher.get_by_role("button", name="Lưu và chấm lại", exact=True).click()
        dialog.get_by_role("button", name="Lưu đáp án").click()
        expect(teacher.get_by_text("Đã lưu đáp án mới")).to_be_visible()
        browser.close()
