"""#227 in a real browser: fixing one question never reviews the imported answers of the others."""

import re
from collections.abc import Iterator

import pytest
from fakes import make_pdf
from playwright.sync_api import Page, expect, sync_playwright
from test_m1 import WEB_URL
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api
from test_manual_flow import expect_saved, new_test, options, shot, teacher_page

KEY_PDF = make_pdf(text=") Tj ET BT /F1 12 Tf 20 80 Td (".join(["1. TREU", "2. B"]))
QUESTIONS = [
    {"number": 1, "questionType": "tfng", "prompt": "Zorbs swim."},
    {"number": 2, "questionType": "multiple_choice", "prompt": "Pick", "options": ["red", "blue"]},
    {"number": 3, "questionType": "short_answer", "prompt": "They eat ___.", "answers": ["moss"]},
]
FLAGGED, UNREVIEWED = (False, True), (False, False)


@pytest.fixture(scope="module")
def teacher(servers: None) -> Iterator[Page]:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        yield teacher_page(browser, "keep-teacher@test.local", [])[0]
        browser.close()


@pytest.fixture
def tid(teacher: Page) -> str:
    """The key of 1 and 2 comes from a PDF: 1 is flagged, 2 waits for a review. The teacher typed 3."""
    test = api(teacher, "POST", "/api/tests", {
        "title": "Đề nhập đáp án", "sourceType": "self_authored", "testType": "course",
        "durationMinutes": 60, "authoring": "manual"}, 201)  # fmt: skip
    sections = [{"title": "Phần 1", "body": "Zorbs eat moss.", "questions": QUESTIONS}]
    api(teacher, "PUT", f"/api/tests/{test['id']}/structure", {"sections": sections})
    base = f"{WEB_URL}/api/tests/{test['id']}"
    pdf = {"content-type": "application/pdf"}
    sent = teacher.request.put(f"{base}/key-source", data=KEY_PDF, headers=pdf)
    assert sent.ok, sent.text()
    assert teacher.request.post(f"{base}/key/import").ok
    assert state(teacher, test["id"]) == {1: FLAGGED, 2: UNREVIEWED, 3: (True, False)}
    return str(test["id"])


def state(page: Page, tid: str) -> dict[int, tuple[bool, bool]]:
    items = api(page, "GET", f"/api/tests/{tid}/key")["items"]
    return {i["number"]: (i["reviewed"], i["flagged"]) for i in items}


def question(page: Page, number: int) -> Page:
    return page.get_by_role("group", name=f"Câu hỏi {number}", exact=True)  # type: ignore[return-value]


@pytest.mark.e2e
def test_editing_another_question_keeps_flags_and_blocks_publishing(teacher: Page, tid: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    row = teacher.get_by_role("button", name=re.compile("^Duyệt câu 1"))
    label = row.inner_text()
    teacher.get_by_role("link", name=re.compile("^2")).click()
    question(teacher, 3).get_by_label("Đề câu hỏi").fill("They only eat ___.")
    expect_saved(teacher)
    # Saved a second time by the same page, and once more on the way out.
    question(teacher, 3).get_by_label("Đề câu hỏi").fill("They mostly eat ___.")
    expect_saved(teacher)
    question(teacher, 3).get_by_label("Đề câu hỏi").fill("They all eat ___.")
    teacher.get_by_role("link", name="3. Duyệt đáp án").click()
    expect(teacher.get_by_text("Đã duyệt 1/3")).to_be_visible()
    expect(row).to_have_text(label)
    shot(teacher, "keep-key")
    assert state(teacher, tid) == {1: FLAGGED, 2: UNREVIEWED, 3: (True, False)}
    prompts = [q["prompt"] for q in api(teacher, "GET", f"/api/tests/{tid}")["sections"][0]["questions"]]
    assert prompts[2] == "They all eat ___."
    teacher.get_by_role("link", name="4. Xuất bản").click()
    expect(teacher.get_by_role("heading", name="Chưa xuất bản được")).to_be_visible()
    expect(teacher.get_by_role("button", name="Xuất bản đề")).to_be_disabled()
    res = teacher.request.post(f"{WEB_URL}/api/tests/{tid}/publish")
    assert (res.status, res.json()["blockers"]) == (409, ["unreviewed_answer"])


@pytest.mark.e2e
def test_deleting_adding_and_changing_questions_on_the_page(teacher: Page, tid: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    question(teacher, 1).get_by_role("button", name="Xóa câu").click()
    expect_saved(teacher)
    assert state(teacher, tid) == {1: UNREVIEWED, 2: (True, False)}
    teacher.get_by_role("button", name="Thêm câu hỏi").click()
    question(teacher, 3).get_by_label("Đáp án câu hỏi 3").fill("fern")
    expect_saved(teacher)
    assert state(teacher, tid) == {1: UNREVIEWED, 2: (True, False), 3: (True, False)}
    # 2 was opened with its answer: another limit can make that answer wrong. 3 was typed just now.
    for number in (2, 3):
        question(teacher, number).get_by_label("Giới hạn từ").fill("2")
    expect_saved(teacher)
    assert state(teacher, tid) == {1: UNREVIEWED, 2: UNREVIEWED, 3: (True, False)}
    # Picking another answer is the teacher's own answer.
    question(teacher, 1).get_by_role("button", name="Chọn A là đáp án đúng").click()
    expect_saved(teacher)
    assert state(teacher, tid) == {1: (True, False), 2: UNREVIEWED, 3: (True, False)}


@pytest.mark.e2e
def test_a_page_left_open_does_not_undo_or_review_the_key(teacher: Page, tid: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    expect(question(teacher, 1)).to_be_visible()
    # Another tab corrects the misread answer but does not review it.
    items = {"items": [{"number": 1, "answers": ["FALSE"]}]}
    api(teacher, "PUT", f"/api/tests/{tid}/key/items", items)
    question(teacher, 3).get_by_label("Đề câu hỏi").fill("They only eat ___.")
    expect_saved(teacher)
    key = api(teacher, "GET", f"/api/tests/{tid}/key")["items"]
    assert (key[0]["answers"], key[0]["reviewed"], key[0]["flagged"]) == (["FALSE"], False, True)


@pytest.mark.e2e
def test_a_typed_test_is_published_without_a_second_review(teacher: Page) -> None:
    """The answer is picked before its options are written, and the page saves in between."""
    tid = new_test(teacher, "Tự soạn", "Đề gõ tay")
    teacher.get_by_role("button", name="Tạo câu").click()
    teacher.get_by_role("button", name="Thêm câu hỏi").click()
    q1 = question(teacher, 1)
    q1.get_by_label("Đề câu hỏi").fill("Where do zorbs live?")
    q1.get_by_role("button", name="Chọn B là đáp án đúng").click()
    expect_saved(teacher)
    options(q1, "trees")
    expect_saved(teacher)
    options(q1, "trees", "caves", "rivers")
    expect_saved(teacher)
    assert state(teacher, tid) == {1: (True, False)}
    assert teacher.request.post(f"{WEB_URL}/api/tests/{tid}/publish").ok
