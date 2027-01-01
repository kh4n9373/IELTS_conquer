"""#267 in a real browser: a teacher picks a key file, reads it, sees what needs a look and reviews it.
All questions and answers are invented."""

from collections.abc import Iterator
from typing import Any

import pytest
from fakes import docx_table, make_docx, make_pdf
from playwright.sync_api import Page, Route, expect, sync_playwright
from test_m1 import WEB_URL
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api
from test_manual_flow import expect_saved, shot, teacher_page

LETTERS = {"questionType": "multiple_choice", "options": ["red", "blue", "green", "grey"]}
QUESTIONS: list[dict[str, Any]] = [
    {"number": 1, "questionType": "tfng", "prompt": "Zorbs swim."},
    {"number": 2, "questionType": "tfng", "prompt": "Zorbs fly."},
    {"number": 3, "questionType": "note_completion", "wordLimit": 2, "prompt": "Roofs of ___."},
    {"number": 4, "questionType": "short_answer", "prompt": "They sleep in the ___."},
    {"number": 5, "prompt": "Pick a colour.", **LETTERS},
    {"number": 6, "prompt": "Pick another colour.", **LETTERS},
]
CHOOSE, READ = "Nhập đáp án từ file", "Đọc đáp án"


@pytest.fixture(scope="module")
def teacher(servers: None) -> Iterator[Page]:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        yield teacher_page(browser, "key-file-teacher@test.local", [])[0]
        browser.close()


@pytest.fixture
def tid(teacher: Page) -> str:
    test = api(teacher, "POST", "/api/tests", {
        "title": "Đề có file đáp án", "sourceType": "self_authored", "testType": "course",
        "durationMinutes": 60, "authoring": "manual"}, 201)  # fmt: skip
    sections = [{"title": "Phần 1", "body": "Zorbs eat moss.", "questions": QUESTIONS}]
    api(teacher, "PUT", f"/api/tests/{test['id']}/structure", {"sections": sections})
    return str(test["id"])


def choose(page: Page, name: str, data: bytes, label: str = CHOOSE) -> None:
    # No type, like a computer without Word.
    page.get_by_label(label, exact=True).set_input_files({"name": name, "mimeType": "", "buffer": data})


def key(page: Page, tid: str) -> dict[int, tuple[list[str], bool, bool]]:
    items = api(page, "GET", f"/api/tests/{tid}/key")["items"]
    return {i["number"]: (i["answers"], i["reviewed"], i["flagged"]) for i in items}


def printed(page: Page, html: str) -> bytes:
    """A PDF made the way a teacher makes one: printed by a real program."""
    paper = page.context.browser.new_page()  # type: ignore[union-attr]
    paper.set_content(html)
    data = paper.pdf()
    paper.close()
    return data


@pytest.mark.e2e
def test_read_then_review(teacher: Page, tid: str) -> None:
    typed = {"items": [{"number": 4, "answers": ["harbour"]}, {"number": 5, "answers": ["B"]}]}
    api(teacher, "PUT", f"/api/tests/{tid}/key/items", typed)
    api(teacher, "POST", f"/api/tests/{tid}/key/review", {"items": typed["items"][1:]})
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    rows = [("1", "TRUE"), ("2", "YES"), ("3", "clay roof tiles"), ("4", "port"), ("5", "D"), ("13", "A")]
    choose(teacher, "dap-an.docx", make_docx(docx_table(*rows)))
    expect(teacher.get_by_text("dap-an.docx")).to_be_visible()
    shot(teacher, "key-file-chosen")
    assert key(teacher, tid).keys() == {4, 5}  # nothing is read yet

    teacher.get_by_role("button", name=READ).click()
    summary = teacher.get_by_role("status").filter(has_text="câu đã điền từ file")
    for text in ("3câu đã điền từ file", "3câu cần xem lạiCâu 2, 3, 5", "1câu chưa có đáp ánCâu 6",
                 "1số trong file không có trong đềSố 13"):  # fmt: skip
        expect(summary).to_contain_text(text)
    for text in ("chỉ nhận TRUE, FALSE", "Đáp án có 3 từ, câu này cho tối đa 2 từ.", "Giữ đáp án bạn đã gõ.",
                 "File ghi D. Đang giữ B mà bạn đã duyệt."):  # fmt: skip
        expect(teacher.get_by_text(text)).to_be_visible()
    expect(teacher.get_by_text("Đã duyệt 0/6")).to_be_visible()
    shot(teacher, "key-file-done")
    assert key(teacher, tid) == {
        1: (["TRUE"], False, False), 2: (["YES"], False, True), 3: (["clay roof tiles"], False, True),
        4: (["harbour"], False, False), 5: (["B"], True, True),
    }  # fmt: skip

    teacher.get_by_role("button", name="Duyệt các câu không gắn cờ").click()
    expect(teacher.get_by_text("Đã duyệt 2/6")).to_be_visible()
    # The reasons are still there after a look at another step.
    teacher.get_by_role("link", name="2. Câu hỏi").click()
    teacher.get_by_role("link", name="3. Duyệt đáp án").click()
    expect(teacher.get_by_text("Đáp án có 3 từ")).to_be_visible()
    teacher.set_viewport_size({"width": 390, "height": 844})
    shot(teacher, "key-file-phone")
    # A block for each question: nothing is off to the side.
    wide = "[document.body, document.querySelector('.key-draft')].some(e => e.scrollWidth > innerWidth)"
    assert teacher.evaluate(wide) is False
    teacher.set_viewport_size({"width": 1280, "height": 720})

    # Another file fills again, but not what was reviewed.
    choose(teacher, "moi.PDF", make_pdf(text="1. FALSE 2. FALSE"), "Chọn file khác")
    teacher.get_by_role("button", name=READ).click()
    expect(summary).to_contain_text("1câu đã điền từ file")
    assert (key(teacher, tid)[1], key(teacher, tid)[2]) == ((["TRUE"], True, True), (["FALSE"], False, False))


@pytest.mark.e2e
def test_files_that_cannot_be_read(teacher: Page, tid: str) -> None:
    api(teacher, "PUT", f"/api/tests/{tid}/key/items", {"items": [{"number": 1, "answers": ["TRUE"]}]})
    before = key(teacher, tid)
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    label = CHOOSE
    for name, data, says, read in (
        ("anh.jpg", b"x", "Không nhận ảnh: anh.jpg", False),
        ("cu.doc", b"x", "Không nhận Word đời cũ: cu.doc", False),
        ("bang.xlsx", b"x", "Không nhận loại file này: bang.xlsx", False),
        ("scan.pdf", make_pdf(text=None), "PDF này là bản scan: scan.pdf", True),
        ("bai-doc.docx", make_docx("Zorbs swim."), "Không tìm thấy đáp án nào trong bai-doc.docx", True),
        ("hong.docx", b"PK broken", "Không đọc được file: hong.docx", True),
    ):
        choose(teacher, name, data, label)
        if read:
            teacher.get_by_role("button", name=READ).click()
        expect(teacher.get_by_role("alert").filter(has_text=says)).to_be_visible()
        label = "Chọn file khác"
    shot(teacher, "key-file-bad")
    assert key(teacher, tid) == before
    source = api(teacher, "GET", f"/api/tests/{tid}/key")
    assert (source["source"], source["scan"]) == (None, None)


@pytest.mark.e2e
def test_an_answer_not_saved_yet_is_never_replaced(teacher: Page, tid: str) -> None:
    held: list[Route] = []
    # Typed in step 2, whose save fails, and in step 3, whose save arrives after the file was read.
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    teacher.route("**/structure", lambda route: route.abort())
    question = teacher.get_by_role("group", name="Câu hỏi 4", exact=True)
    question.get_by_label("Đáp án câu hỏi 4").fill("harbour")
    expect(teacher.get_by_role("alert")).to_be_visible()
    teacher.get_by_role("link", name="3. Duyệt đáp án").click()
    teacher.route("**/key/items", lambda route: held.append(route))
    choose(teacher, "dap-an.docx", make_docx("1. TRUE", "3. copper", "4. port"))
    teacher.get_by_label("Đáp án câu 3").fill("moss")
    teacher.get_by_role("button", name=READ).click()
    expect(teacher.get_by_text("câu đã điền từ file")).to_be_visible()
    assert key(teacher, tid) == {1: (["TRUE"], False, False)}
    held[0].continue_()
    expect(teacher.get_by_role("button", name="Duyệt câu 3")).to_be_enabled()
    teacher.unroute("**/structure")
    teacher.get_by_role("link", name="2. Câu hỏi").click()
    teacher.get_by_role("group", name="Câu hỏi 6", exact=True).get_by_label("Đề câu hỏi").fill("Pick grey.")
    expect_saved(teacher)
    found = key(teacher, tid)
    assert (found[3][0], found[4][0]) == (["moss"], ["harbour"])
    teacher.unroute("**/key/items")


@pytest.mark.e2e
def test_a_failed_step_3_save_is_never_replaced_by_a_file(teacher: Page, tid: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    teacher.route("**/key/items", lambda route: route.abort(), times=1)
    teacher.get_by_label("Đáp án câu 3").fill("moss")
    teacher.get_by_label("Đáp án câu 3").press("Tab")
    expect(teacher.get_by_text("Đáp án bạn vừa sửa ở bước 3 cho câu 3 chưa lưu được")).to_be_visible()
    choose(teacher, "dap-an.docx", make_docx("1. TRUE", "3. copper"))
    teacher.get_by_role("button", name=READ).click()
    expect(teacher.get_by_text("câu đã điền từ file")).to_be_visible()
    assert key(teacher, tid) == {1: (["TRUE"], False, False)}
    expect(teacher.get_by_text("Đáp án bạn vừa sửa ở bước 3 cho câu 3 chưa lưu được")).to_be_visible()


@pytest.mark.e2e
def test_picking_after_another_tab_approves_a_file_answer(teacher: Page, tid: str) -> None:
    """P1 of #357: once step 2 has seen an imported answer, approving it elsewhere does not drop a pick."""
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    choose(teacher, "dap-an.docx", make_docx("5. B"))
    teacher.get_by_role("button", name=READ).click()
    expect(teacher.get_by_text("câu đã điền từ file")).to_be_visible()
    teacher.get_by_role("link", name="2. Câu hỏi").click()
    q5 = teacher.get_by_role("group", name="Câu hỏi 5", exact=True)
    expect(q5.get_by_role("button", name="Chọn B là đáp án đúng")).to_have_attribute("aria-pressed", "true")
    other = teacher.context.new_page()
    other.goto(f"{WEB_URL}/tests/{tid}/key")
    other.get_by_role("button", name="Duyệt câu 5").click()
    expect(other.get_by_role("button", name="Duyệt câu 5")).to_have_attribute("aria-pressed", "true")
    other.close()
    q5.get_by_role("button", name="Chọn A là đáp án đúng").click()
    expect_saved(teacher)
    assert key(teacher, tid)[5] == (["A"], False, True)


@pytest.mark.e2e
def test_a_printed_pdf(teacher: Page, tid: str) -> None:
    cells = "".join(
        f"<tr><td>{n}<td>{a}" for n, a in [(1, "TRUE"), (2, "NOT GIVEN"), (3, "copper wire"), ("5-6", "B, D")]
    )
    table = f"<h1>Answer key</h1><table border=1 cellpadding=8><tr><th>Câu<th>Đáp án{cells}</table>"
    lines = "<p>1. TRUE<p>2. NOT GIVEN<p>Q3: copper wire<p>Questions 5-6: B, D"
    for number, html in enumerate((table, table.replace("<table", "<table width=100%"), lines)):
        data = printed(teacher, html)
        teacher.goto(f"{WEB_URL}/tests/{tid}/key")
        choose(teacher, f"in-{number}.pdf", data)
        teacher.get_by_role("button", name=READ).click()
        expect(teacher.get_by_text("câu đã điền từ file")).to_be_visible()
        assert key(teacher, tid) == {
            1: (["TRUE"], False, False), 2: (["NOT GIVEN"], False, False),
            3: (["copper wire"], False, False), 5: (["B"], False, True), 6: (["D"], False, True),
        }  # fmt: skip
