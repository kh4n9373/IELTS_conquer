"""#227 in a real browser: fixing one question never reviews the imported answers of the others."""

import re
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fakes import make_pdf
from playwright.sync_api import APIResponse, Page, Route, expect, sync_playwright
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
    with confirmed_save(teacher):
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
    assert (res.status, res.json()["blockers"]) == (409, ["unreviewed_answer", "answer_not_option"])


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


# ---- a save the page never got an answer to ----

STRUCTURE = re.compile(r"/api/tests/[^/]+/structure$")
RIGHT, WRONG = "Chọn B là đáp án đúng", "Chọn A là đáp án đúng"


def pick(page: Page, name: str) -> None:
    question(page, 2).get_by_role("button", name=name).click()


def answers(page: Page, tid: str) -> dict[int, tuple[list[str], bool, bool]]:
    items = api(page, "GET", f"/api/tests/{tid}/key")["items"]
    return {i["number"]: (i["answers"], i["reviewed"], i["flagged"]) for i in items}


@contextmanager
def lost_save(page: Page, *, arrives: bool) -> Iterator[None]:
    """The next save fails for the page; with `arrives`, the server has it all the same."""

    def drop(route: Route) -> None:
        if arrives:
            assert route.fetch().ok
        route.abort()

    page.route(STRUCTURE, drop, times=1)
    yield
    expect(page.get_by_role("alert")).to_be_visible()


@contextmanager
def confirmed_save(page: Page) -> Iterator[None]:
    with page.expect_response(lambda r: r.request.method == "PUT" and bool(STRUCTURE.search(r.url))) as saved:
        yield
    assert saved.value.ok
    expect(page.get_by_role("status").filter(has_text="Đang lưu…")).to_have_count(0)
    expect(page.get_by_role("alert")).to_have_count(0)


@pytest.mark.e2e
@pytest.mark.parametrize("arrives", [True, False])
def test_going_back_to_the_old_answer_after_a_lost_save(teacher: Page, tid: str, arrives: bool) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    with lost_save(teacher, arrives=arrives):
        pick(teacher, WRONG)
    with confirmed_save(teacher):
        pick(teacher, RIGHT)
    # 1 was never touched, so it is still flagged; 2 was picked by the teacher.
    assert answers(teacher, tid) == {
        1: (["TREU"], False, True), 2: (["B"], True, False), 3: (["moss"], True, False),
    }  # fmt: skip


@pytest.mark.e2e
@pytest.mark.parametrize("comes_back", [False, True])
def test_going_back_to_the_old_answer_and_leaving_while_a_save_is_running(
    teacher: Page, tid: str, comes_back: bool
) -> None:
    held: list[tuple[Route, APIResponse]] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    teacher.route(STRUCTURE, lambda route: held.append((route, route.fetch())), times=1)
    pick(teacher, WRONG)
    for _ in range(100):
        if held:
            break
        teacher.wait_for_timeout(50)
    [(route, response)] = held
    assert answers(teacher, tid)[2][0] == ["A"]  # the server has it, the page does not know yet
    pick(teacher, RIGHT)
    teacher.get_by_role("link", name="3. Duyệt đáp án").click()
    expect(teacher.get_by_label("Đáp án câu 2")).to_be_visible()
    if comes_back:
        teacher.get_by_role("link", name=re.compile("^2")).click()
        picked = question(teacher, 2).get_by_role("button", name=RIGHT)
        expect(picked).to_have_attribute("aria-pressed", "true")
    teacher.wait_for_timeout(300)
    with confirmed_save(teacher):
        route.fulfill(response=response)
        teacher.wait_for_timeout(1500)
    assert answers(teacher, tid)[2] == (["B"], True, False)
    assert state(teacher, tid)[1] == FLAGGED


def stall_a_wrong_pick(page: Page, tid: str) -> Route:
    """The save of a wrong pick arrives but never ends for the page; then the right one is picked."""
    held: list[Route] = []
    page.goto(f"{WEB_URL}/tests/{tid}/structure")

    def hold(route: Route) -> None:
        assert route.fetch().ok
        held.append(route)

    page.route(STRUCTURE, hold, times=1)
    pick(page, WRONG)
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    assert answers(page, tid)[2][0] == ["A"]
    pick(page, RIGHT)
    return held[0]


@pytest.mark.e2e
def test_publishing_during_a_stalled_save_uses_the_last_answer(teacher: Page, tid: str) -> None:
    items = [{"number": 1, "answers": ["TRUE"]}]
    api(teacher, "PUT", f"/api/tests/{tid}/key/items", {"items": items})
    api(teacher, "POST", f"/api/tests/{tid}/key/review", {"items": items})
    stalled = stall_a_wrong_pick(teacher, tid)
    teacher.get_by_role("link", name="4. Xuất bản").click()
    teacher.get_by_role("button", name="Xuất bản đề").click()
    expect(teacher.get_by_text("Đề đã xuất bản")).to_be_visible()
    assert answers(teacher, tid)[2] == (["B"], True, False)
    stalled.abort()


@pytest.mark.e2e
def test_a_save_that_never_ends_does_not_hold_back_later_edits(teacher: Page, tid: str) -> None:
    stalled = stall_a_wrong_pick(teacher, tid)
    with confirmed_save(teacher):
        teacher.get_by_role("link", name="3. Duyệt đáp án").click()
    assert answers(teacher, tid)[2] == (["B"], True, False)
    teacher.get_by_role("link", name=re.compile("^2")).click()
    with confirmed_save(teacher):
        question(teacher, 3).get_by_label("Đề câu hỏi").fill("They all eat ___.")
        pick(teacher, WRONG)
    assert answers(teacher, tid)[2] == (["A"], True, False)
    assert state(teacher, tid)[1] == FLAGGED
    stalled.abort()


@pytest.mark.e2e
def test_leaving_after_a_lost_save_and_going_back_to_the_old_answer(teacher: Page, tid: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    with lost_save(teacher, arrives=True):
        pick(teacher, WRONG)
    teacher.get_by_role("link", name="3. Duyệt đáp án").click()
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("A")
    teacher.get_by_role("link", name=re.compile("^2")).click()
    pick(teacher, RIGHT)
    expect_saved(teacher)
    assert answers(teacher, tid)[2] == (["B"], True, False)
    assert state(teacher, tid)[1] == FLAGGED


@pytest.mark.e2e
@pytest.mark.parametrize("arrives", [True, False])
def test_answers_nobody_touched_stay_unreviewed_after_a_lost_save(
    teacher: Page, tid: str, arrives: bool
) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    before = answers(teacher, tid)
    with lost_save(teacher, arrives=arrives):
        question(teacher, 3).get_by_label("Đề câu hỏi").fill("They only eat ___.")
    with confirmed_save(teacher):
        question(teacher, 3).get_by_label("Đề câu hỏi").fill("They all eat ___.")
    assert answers(teacher, tid) == before


@pytest.mark.e2e
@pytest.mark.parametrize("arrives", [True, False])
def test_a_new_question_whose_save_was_lost(teacher: Page, tid: str, arrives: bool) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    before = answers(teacher, tid)
    with lost_save(teacher, arrives=arrives):
        teacher.get_by_role("button", name="Thêm câu hỏi").click()
        question(teacher, 4).get_by_label("Đáp án câu hỏi 4").fill("fern")
    with confirmed_save(teacher):
        question(teacher, 4).get_by_label("Đề câu hỏi").fill("They hide in ___.")
    assert answers(teacher, tid) == before | {4: (["fern"], True, False)}
    [section] = api(teacher, "GET", f"/api/tests/{tid}")["sections"]
    assert [q["number"] for q in section["questions"]] == [1, 2, 3, 4]
