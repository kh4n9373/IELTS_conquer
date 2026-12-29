"""#223 in a real browser: a long test is saved, and one the server refuses for its size stays on the page."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect, sync_playwright
from test_keep_review_state_flow import confirmed_save
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api
from test_manual_flow import new_test, options, shot, teacher_page

BODY = "Nội dung (bài đọc, đoạn văn…)"
PASSAGE = ("Rừng ngập mặn giữ đất ở đồng bằng. 😀\n" * 1400)[:48_000].strip()
assert len(PASSAGE.encode()) > 64 * 1024  # what every request was held to before
OPTION = ("Rừng đước 😀 " * 40)[:270].strip()


@pytest.fixture(scope="module")
def teacher(servers: None) -> Iterator[Page]:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        yield teacher_page(browser, "long-test-teacher@test.local", [])[0]
        browser.close()


@pytest.mark.e2e
def test_a_long_test_is_still_there_after_a_reload(teacher: Page) -> None:
    tid = new_test(teacher, "Tự soạn", "Đề dài")
    teacher.get_by_role("button", name="Tạo câu").click()
    teacher.get_by_label(BODY).fill(PASSAGE)
    teacher.get_by_role("button", name="Thêm câu hỏi").click()
    question = teacher.get_by_role("group", name="Câu hỏi 1")
    question.get_by_label("Đề câu hỏi").fill("Which one?")
    with confirmed_save(teacher):
        options(question, OPTION, "caves", "moss", "fern")
    assert api(teacher, "GET", f"/api/tests/{tid}")["sections"][0]["body"] == PASSAGE
    teacher.reload()
    expect(teacher.get_by_label(BODY)).to_have_value(PASSAGE)
    expect(question.get_by_label("Các lựa chọn A")).to_have_value(OPTION)


@pytest.mark.e2e
def test_a_test_refused_for_its_size_says_so_and_stays_on_the_page(teacher: Page) -> None:
    tid = new_test(teacher, "Tự soạn", "Đề quá dài")
    teacher.get_by_role("button", name="Tạo câu").click()
    body = teacher.get_by_label(BODY)
    too_long = "Zorbs eat moss. " * 400_000
    # 6.4 MB in one box, past the box's own limit: a real test gets there only with many passages.
    body.evaluate(
        """(box, text) => {
          Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(box, text);
          box.dispatchEvent(new Event('input', { bubbles: true }));
        }""",
        too_long,
    )
    alert = teacher.get_by_role("alert")
    expect(alert).to_contain_text("Nội dung quá dài nên chưa lưu được", timeout=20000)
    assert body.input_value() == too_long
    shot(teacher, "too-long")
    # The next step does not open, so the text is not left behind.
    teacher.get_by_role("button", name="Tiếp tục").click()
    expect(alert).to_contain_text("Nội dung quá dài nên chưa lưu được", timeout=20000)
    assert body.input_value() == too_long
    with confirmed_save(teacher):
        body.fill("Zorbs eat moss.")
    expect(alert).to_have_count(0)
    assert api(teacher, "GET", f"/api/tests/{tid}")["sections"][0]["body"] == "Zorbs eat moss."
