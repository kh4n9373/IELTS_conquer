"""#354, #347, #353, #355 in a real browser: no other answer than the one the teacher meant is approved or
published without a word."""

import re

import pytest
from playwright.sync_api import Page, Route, expect
from test_corrected_answer_flow import (
    ITEMS,
    KEY,
    approve,
    approve_all,
    correct_question,
    fill_and_leave,
    slow_pick,
    typed,
)
from test_keep_review_state_flow import (
    RIGHT,
    STRUCTURE,
    WRONG,
    answers,
    confirmed_save,
    pick,
    question,
)
from test_keep_review_state_flow import teacher as teacher  # noqa: PLC0414
from test_keep_review_state_flow import tid as tid  # noqa: PLC0414
from test_late_save_flow import expect_right_answer, leave, reopen, wait_for
from test_m1 import WEB_URL
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api
from test_manual_flow import shot

CHANGED = "Đáp án vừa thay đổi. Hãy xem lại rồi duyệt."


@pytest.fixture
def ready(teacher: Page, tid: str) -> str:
    """Every answer is approved: 1 is TRUE, 2 is B, 3 is moss."""
    url = f"/api/tests/{tid}/key"
    api(teacher, "PUT", f"{url}/items", {"items": [{"number": 1, "answers": ["TRUE"]}]})
    items = [{"number": n, "answers": [a]} for n, a in ((1, "TRUE"), (2, "B"), (3, "moss"))]
    api(teacher, "POST", f"{url}/review", {"items": items})
    return tid


def lose(page: Page, where: re.Pattern[str]) -> list[Route]:
    """The next request to there never arrives. Nothing on the page has to say so."""
    lost: list[Route] = []

    def drop(route: Route) -> None:
        lost.append(route)
        route.abort()

    page.route(where, drop, times=1)
    return lost


def step_4(page: Page) -> None:
    page.get_by_role("link", name="4. Xuất bản").click()


def expect_not_publishable(page: Page, why: str) -> None:
    expect(page.get_by_role("heading", name="Chưa xuất bản được")).to_be_visible()
    expect(page.get_by_text(why)).to_be_visible()
    expect(page.get_by_role("button", name="Xuất bản đề")).to_be_disabled()


@pytest.mark.e2e
def test_a_pick_whose_save_failed_after_leaving_is_not_passed_over(teacher: Page, ready: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{ready}/structure")
    lost = lose(teacher, STRUCTURE)
    pick(teacher, WRONG)
    leave(teacher)
    wait_for(teacher, lambda: lost)
    expect(teacher.get_by_text("Phần bạn vừa sửa ở bước 2 (Câu hỏi) chưa lưu xong")).to_be_visible()
    shot(teacher, "354-step3")
    step_4(teacher)
    expect_not_publishable(teacher, "Phần bạn vừa sửa ở bước 2 (Câu hỏi) chưa lưu xong")
    shot(teacher, "354-step4")
    with confirmed_save(teacher):
        reopen(teacher)
    step_4(teacher)
    expect(teacher.get_by_role("heading", name="Sẵn sàng xuất bản")).to_be_visible()
    expect(teacher.get_by_text("chưa lưu xong")).to_have_count(0)
    expect(teacher.get_by_role("button", name="Xuất bản đề")).to_be_enabled()
    assert answers(teacher, ready)[2] == (["A"], True, False)


@pytest.mark.e2e
def test_a_correction_whose_save_failed_after_leaving_is_not_passed_over(teacher: Page, ready: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{ready}/key")
    held: list[Route] = []
    teacher.route(ITEMS, lambda route: held.append(route), times=1)
    fill_and_leave(teacher, 2, "A")
    wait_for(teacher, lambda: held)
    step_4(teacher)
    expect(teacher.get_by_role("button", name="Xuất bản đề")).to_be_disabled()
    held[0].abort()
    expect_not_publishable(teacher, "Đáp án bạn vừa sửa ở bước 3 cho câu 2 chưa lưu được")
    leave(teacher)
    expect(teacher.get_by_text("Đáp án bạn vừa sửa ở bước 3 cho câu 2 chưa lưu được")).to_be_visible()
    correct_question(teacher, 2, "A")
    expect(teacher.get_by_text("chưa lưu được")).to_have_count(0)
    approve(teacher, 2)
    wait_for(teacher, lambda: answers(teacher, ready)[2] == (["A"], True, False))
    step_4(teacher)
    expect(teacher.get_by_role("button", name="Xuất bản đề")).to_be_enabled()


@pytest.mark.e2e
def test_a_lost_correction_of_a_deleted_question_does_not_stop_publishing(teacher: Page, ready: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{ready}/key")
    held: list[Route] = []
    teacher.route(ITEMS, lambda route: held.append(route), times=1)
    fill_and_leave(teacher, 3, "ash")
    wait_for(teacher, lambda: held)
    reopen(teacher)
    held[0].abort()
    with confirmed_save(teacher):
        question(teacher, 3).get_by_role("button", name="Xóa câu").click()
    step_4(teacher)
    expect(teacher.get_by_role("button", name="Xuất bản đề")).to_be_enabled()


@pytest.mark.e2e
def test_an_older_save_does_not_hide_that_a_newer_one_failed(teacher: Page, ready: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{ready}/key")
    held: list[Route] = []
    teacher.route(ITEMS, lambda route: held.append(route))
    fill_and_leave(teacher, 2, "C")
    wait_for(teacher, lambda: held)
    fill_and_leave(teacher, 2, "A")
    wait_for(teacher, lambda: len(held) == 2)
    step_4(teacher)
    held[1].abort()
    teacher.wait_for_timeout(200)
    held[0].fulfill(response=held[0].fetch())
    teacher.unroute(ITEMS)
    expect_not_publishable(teacher, "Đáp án bạn vừa sửa ở bước 3 cho câu 2 chưa lưu được")


@pytest.mark.e2e
def test_opening_step_2_again_does_not_approve_an_answer_turned_down(teacher: Page, tid: str) -> None:
    """A was saved but the page never heard so. The teacher approves B, which is refused, and goes back."""
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    keys: list[Route] = []
    saves: list[Route] = []

    def lost_answer(route: Route) -> None:
        assert route.fetch().ok
        saves.append(route)
        route.abort()

    teacher.route(STRUCTURE, lost_answer, times=1)
    expect_right_answer(teacher)
    teacher.route(KEY, lambda route: keys.append(route))
    pick(teacher, WRONG)
    leave(teacher)
    wait_for(teacher, lambda: saves)
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("B")
    approve(teacher, 2)
    expect(teacher.get_by_text(CHANGED)).to_be_visible()
    teacher.unroute(KEY)
    with confirmed_save(teacher):
        reopen(teacher)
    assert answers(teacher, tid)[2] == (["A"], False, False)


@pytest.mark.e2e
@pytest.mark.parametrize("button", ["one", "all"])
def test_an_answer_hidden_by_the_cursor_is_not_approved(teacher: Page, tid: str, button: str) -> None:
    """The cursor is in the box of question 2, which shows B. Another tab makes it A."""
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    box = teacher.get_by_label("Đáp án câu 2")
    teacher.get_by_label("Đáp án câu 3").fill("ash")
    api(teacher, "PUT", f"/api/tests/{tid}/key/items", {"items": [{"number": 2, "answers": ["A"]}]})
    keys: list[Route] = []
    teacher.route(KEY, lambda route: keys.append(route))
    box.click()  # this saves question 3, and the page reads the key again
    wait_for(teacher, lambda: keys)
    expect(box).to_have_value("B")
    teacher.unroute(KEY)
    ready_to_press = teacher.get_by_role("button", name="Duyệt các câu không gắn cờ")
    expect(ready_to_press).to_be_enabled()
    expect(box).to_have_value("B")
    if button == "one":
        approve(teacher, 2)
    else:
        approve_all(teacher)
    expect(teacher.get_by_text(CHANGED)).to_be_visible()
    assert answers(teacher, tid)[2] == (["A"], False, False)
    expect(box).to_have_value("A")
    approve(teacher, 2)  # now it was seen
    wait_for(teacher, lambda: answers(teacher, tid)[2][1])


@pytest.mark.e2e
@pytest.mark.parametrize("then", ["approved", "approved with the others", "picked again"])
def test_a_slow_pick_from_before_a_reload(teacher: Page, tid: str, then: str) -> None:
    held = slow_pick(teacher, tid)
    teacher.reload()
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("B")
    if then == "approved":
        approve(teacher, 2)
    elif then == "approved with the others":
        approve_all(teacher)
    else:
        reopen(teacher)
        pick(teacher, "Chọn B là đáp án đúng")
        pick(teacher, WRONG)
        with confirmed_save(teacher):
            pick(teacher, RIGHT)
            question(teacher, 1).get_by_label("Đề câu hỏi").fill("Zorbs fly.")
    if then != "picked again":
        wait_for(teacher, lambda: answers(teacher, tid)[2][1])
    before = answers(teacher, tid)[2]
    assert held.fetch().ok
    # Approving all does not turn an older pick down: it is there to be looked at.
    after = (["A"], False, True) if then == "approved with the others" else before
    assert answers(teacher, tid)[2] == after
    assert before[0] == ["B"]


@pytest.mark.e2e
@pytest.mark.parametrize("button", ["one", "all"])
def test_a_pick_after_a_slow_approval_replaces_the_imported_answer(
    teacher: Page, tid: str, button: str
) -> None:
    """B came from a file. Its approval is still on its way when the teacher picks A in step 2."""
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    held: list[Route] = []
    review = re.compile(r"/key/review$")
    teacher.route(review, lambda route: held.append(route))
    if button == "one":
        approve(teacher, 2)
    else:
        approve_all(teacher)
    wait_for(teacher, lambda: held)
    reopen(teacher)
    expect_right_answer(teacher)
    teacher.route(STRUCTURE, lambda route: held.append(route))
    pick(teacher, WRONG)
    wait_for(teacher, lambda: len(held) == 2)
    for route in held:
        route.fulfill(response=route.fetch())
    teacher.unroute(review)
    teacher.unroute(STRUCTURE)
    wait_for(teacher, lambda: answers(teacher, tid)[2] == (["A"], True, False))


@pytest.mark.e2e
def test_only_a_reload_goes_on_as_the_same_page(teacher: Page, tid: str) -> None:
    def save(page: Page, text: str) -> tuple[int, int]:
        with page.expect_request(lambda r: r.method == "PUT" and bool(STRUCTURE.search(r.url))) as sent:
            question(page, 1).get_by_label("Đề câu hỏi").fill(text)
        body = sent.value.post_data_json
        return body["save"]["page"], body["save"]["number"]

    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    page, number = save(teacher, "Zorbs fly.")
    expect(teacher.get_by_text("Đang lưu…")).to_have_count(0)
    teacher.reload()
    again, later = save(teacher, "Zorbs run.")
    assert (again, later > number) == (page, True)
    with teacher.expect_popup() as opened:  # like a duplicated tab, it gets a copy of the session storage
        teacher.evaluate("url => { window.open(url) }", teacher.url)
    assert save(opened.value, "Zorbs hop.")[0] != page
    opened.value.close()


@pytest.mark.e2e
def test_step_2_shows_each_answer_beside_its_own_question(teacher: Page, tid: str) -> None:
    """Another tab deletes question 1 while this one is on step 3."""
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    expect(teacher.get_by_label("Đáp án câu 3")).to_have_value("moss")
    tab = teacher.context.new_page()
    tab.goto(f"{WEB_URL}/tests/{tid}/structure")
    with confirmed_save(tab):
        question(tab, 1).get_by_role("button", name="Xóa câu").click()
    tab.close()
    reopen(teacher)
    expect_right_answer(teacher)
    expect(typed(teacher)).to_have_value("moss")
