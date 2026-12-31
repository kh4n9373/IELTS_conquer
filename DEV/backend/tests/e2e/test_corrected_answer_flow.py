"""#260, #255, #261 in a real browser: an answer corrected in step 3 is never undone by an older one."""

import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import APIResponse, Locator, Page, Route, expect
from test_keep_review_state_flow import (
    KEY_PDF,
    STRUCTURE,
    WRONG,
    answers,
    confirmed_save,
    lost_save,
    pick,
    question,
)
from test_keep_review_state_flow import teacher as teacher  # noqa: PLC0414
from test_keep_review_state_flow import tid as tid  # noqa: PLC0414
from test_late_save_flow import (
    PROMPT,
    expect_right_answer,
    land,
    leave,
    reopen,
    wait_for,
)
from test_m1 import WEB_URL
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api
from test_manual_flow import shot

ITEMS = re.compile(r"/key/items$")
KEY = re.compile(r"/api/tests/[^/]+/key$")


def prompts(page: Page, tid: str) -> list[str]:
    return [q["prompt"] for q in api(page, "GET", f"/api/tests/{tid}")["sections"][0]["questions"]]


def correct_question(page: Page, number: int, answer: str) -> None:
    box = page.get_by_label(f"Đáp án câu {number}")
    box.fill(answer)
    with page.expect_response(lambda r: r.request.method == "PUT" and bool(ITEMS.search(r.url))) as saved:
        box.press("Tab")
    assert saved.value.ok


def typed(page: Page, number: int = 3) -> Locator:
    return question(page, number).get_by_label(f"Đáp án câu hỏi {number}")


@pytest.mark.e2e
@pytest.mark.parametrize("first", ["never arrived", "arrived", "running"])
def test_reopening_the_step_shows_the_correction(teacher: Page, tid: str, first: str) -> None:
    held: list[Route] = []

    def fail(route: Route) -> None:
        if first == "arrived":
            assert route.fetch().ok
        held.append(route)
        if first != "running":
            route.abort()

    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    teacher.route(STRUCTURE, fail, times=1)
    question(teacher, 3).get_by_label(PROMPT).fill("They only eat ___.")
    typed(teacher).fill("fern")
    wait_for(teacher, lambda: held)
    leave(teacher)
    correct_question(teacher, 3, "ash")
    with confirmed_save(teacher):
        reopen(teacher)
    expect(typed(teacher)).to_have_value("ash")
    assert answers(teacher, tid)[3] == (["ash"], False, False)
    if first == "running":
        land(teacher, held[0])
        expect(typed(teacher)).to_have_value("ash")
        assert answers(teacher, tid)[3] == (["ash"], False, False)
    assert prompts(teacher, tid)[2] == "They only eat ___."
    # The teacher sees the correction and wants the first answer after all.
    with confirmed_save(teacher):
        typed(teacher).fill("fern")
    assert answers(teacher, tid)[3] == (["fern"], True, False)
    leave(teacher)
    expect(teacher.get_by_label("Đáp án câu 3")).to_have_value("fern")
    correct_question(teacher, 3, "ash")
    reopen(teacher)
    expect(typed(teacher)).to_have_value("ash")
    assert answers(teacher, tid)[3] == (["ash"], False, False)


@pytest.mark.e2e
@pytest.mark.parametrize("reopened", [False, True])
def test_the_only_save_lands_after_the_correction(teacher: Page, tid: str, reopened: bool) -> None:
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    teacher.route(STRUCTURE, lambda route: held.append(route), times=1)
    question(teacher, 1).get_by_label(PROMPT).fill("Zorbs fly.")
    typed(teacher).fill("fern")
    wait_for(teacher, lambda: held)
    leave(teacher)
    correct_question(teacher, 3, "ash")
    teacher.get_by_role("button", name=re.compile("^Duyệt câu 3")).click()
    wait_for(teacher, lambda: answers(teacher, tid)[3][1])
    if reopened:
        reopen(teacher)
    land(teacher, held[0])
    if not reopened:
        reopen(teacher)
    expect(typed(teacher)).to_have_value("ash")
    assert answers(teacher, tid)[3] == (["ash"], True, False)
    with confirmed_save(teacher):
        question(teacher, 2).get_by_label(PROMPT).fill("Pick one")
    expect(typed(teacher)).to_have_value("ash")
    assert answers(teacher, tid)[3] == (["ash"], True, False)
    assert prompts(teacher, tid)[:2] == ["Zorbs fly.", "Pick one"]


@pytest.mark.e2e
def test_an_answer_typed_after_a_slow_correction_is_kept(teacher: Page, tid: str) -> None:
    """Step 3 sends its answer, which lands only after step 2 was open again and a newer one was typed."""
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    teacher.route(ITEMS, lambda route: held.append(route), times=1)
    box = teacher.get_by_label("Đáp án câu 3")
    box.fill("fern")
    box.press("Tab")
    wait_for(teacher, lambda: held)
    reopen(teacher)
    land(teacher, held[0])
    with confirmed_save(teacher):
        typed(teacher).fill("ash")
    assert answers(teacher, tid)[3] == (["ash"], True, False)
    expect(typed(teacher)).to_have_value("ash")


@pytest.mark.e2e
def test_an_answer_typed_while_the_old_one_is_sent_again_is_kept(teacher: Page, tid: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    answer = typed(teacher)
    with lost_save(teacher, arrives=False):
        answer.fill("fern")
    leave(teacher)
    correct_question(teacher, 3, "ash")
    held: list[Route] = []
    teacher.route(STRUCTURE, lambda route: held.append(route), times=1)
    reopen(teacher)
    wait_for(teacher, lambda: held)
    answer.fill("oak")
    with confirmed_save(teacher):
        land(teacher, held[0])
        teacher.wait_for_timeout(1000)
    expect(answer).to_have_value("oak")
    assert answers(teacher, tid)[3] == (["oak"], True, False)


@pytest.mark.e2e
def test_the_correction_follows_a_question_that_moves(teacher: Page, tid: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    with lost_save(teacher, arrives=False):
        typed(teacher).fill("fern")
        question(teacher, 1).get_by_role("button", name="Xóa câu").click()
    leave(teacher)
    correct_question(teacher, 3, "ash")
    with confirmed_save(teacher):
        teacher.get_by_role("link", name=re.compile("^2")).click()
    expect(typed(teacher, 2)).to_have_value("ash")
    assert answers(teacher, tid) == {1: (["B"], False, False), 2: (["ash"], False, False)}


@pytest.mark.e2e
def test_a_new_question_keeps_its_correction(teacher: Page, tid: str) -> None:
    """The first save made it. The second, with another edit, is lost, so the page never learns its id."""
    saves: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")

    def hold(route: Route) -> None:
        saves.append(route)
        if len(saves) == 2:
            route.abort()
        elif len(saves) > 2:
            route.continue_()

    teacher.route(STRUCTURE, hold)
    teacher.get_by_role("button", name="Thêm câu hỏi").click()
    typed(teacher, 4).fill("fern")
    wait_for(teacher, lambda: saves)
    question(teacher, 4).get_by_label(PROMPT).fill("They hide in ___.")
    leave(teacher)
    wait_for(teacher, lambda: len(saves) == 2)
    land(teacher, saves[0])
    correct_question(teacher, 4, "ash")
    with confirmed_save(teacher):
        reopen(teacher)
    expect(typed(teacher, 4)).to_have_value("ash")
    assert answers(teacher, tid)[4] == (["ash"], False, False)
    assert prompts(teacher, tid)[3] == "They hide in ___."
    teacher.unroute(STRUCTURE)


def correct_somewhere(page: Page, tid: str, number: int, answer: str, where: str) -> None:
    if where == "this page":
        return correct_question(page, number, answer)
    tab = page.context.new_page()
    tab.goto(f"{WEB_URL}/tests/{tid}/key")
    correct_question(tab, number, answer)
    return tab.close()


@pytest.fixture
def as_built(teacher: Page) -> Iterator[None]:
    """React's StrictMode, only there in development, closes and opens each step once more when it opens.
    That sends unsaved edits at once, where the built page waits a moment."""

    def without_strict_mode(route: Route) -> None:
        response = route.fetch()
        body = response.text()
        assert '["StrictMode"]' in body
        route.fulfill(response=response, body=body.replace('["StrictMode"]', '["Fragment"]'))

    main = re.compile(r"/src/main\.tsx")
    teacher.route(main, without_strict_mode)
    yield
    teacher.unroute(main)


@pytest.mark.e2e
@pytest.mark.usefixtures("as_built")
@pytest.mark.parametrize("where", ["this page", "another tab"])
@pytest.mark.parametrize("typed_before", [False, True])
def test_an_answer_not_changed_since_keeps_its_correction(
    teacher: Page, tid: str, typed_before: bool, where: str
) -> None:
    """Only another question has an unsaved edit. Its slow save is answered just after step 2 reopens."""
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    if typed_before:
        with confirmed_save(teacher):
            typed(teacher).fill("fern")
    teacher.route(STRUCTURE, lambda route: held.append(route), times=1)
    question(teacher, 1).get_by_label(PROMPT).fill("Zorbs fly.")
    wait_for(teacher, lambda: held)
    leave(teacher)
    correct_somewhere(teacher, tid, 3, "ash", where)
    teacher.get_by_role("link", name=re.compile("^2")).click()
    typed(teacher).wait_for()  # not `expect`: its retries can last until the next save has left
    land(teacher, held[0])
    teacher.wait_for_timeout(1500)  # the step sends its edits once more
    expect(typed(teacher)).to_have_value("ash")
    assert answers(teacher, tid)[3] == (["ash"], False, False)
    assert prompts(teacher, tid)[0] == "Zorbs fly."


@pytest.mark.e2e
@pytest.mark.parametrize("where", ["this page", "another tab"])
def test_a_new_question_keeps_the_answer_typed_in_step_3(teacher: Page, tid: str, where: str) -> None:
    """Step 2 made it without an answer, and still has an unsaved edit of it."""
    saves: list[Route] = []

    def hold(route: Route) -> None:
        saves.append(route)
        if len(saves) == 2:
            route.abort()
        elif len(saves) > 2:
            route.continue_()

    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    teacher.route(STRUCTURE, hold)
    teacher.get_by_role("button", name="Thêm câu hỏi").click()
    wait_for(teacher, lambda: saves)
    question(teacher, 4).get_by_label(PROMPT).fill("They hide in ___.")
    leave(teacher)
    wait_for(teacher, lambda: len(saves) == 2)
    land(teacher, saves[0])
    correct_somewhere(teacher, tid, 4, "ash", where)
    with confirmed_save(teacher):
        reopen(teacher)
    expect(typed(teacher, 4)).to_have_value("ash")
    assert answers(teacher, tid)[4] == (["ash"], False, False)
    assert prompts(teacher, tid)[3] == "They hide in ___."
    teacher.unroute(STRUCTURE)


@pytest.mark.e2e
def test_a_save_that_lands_after_an_import_does_not_replace_it(teacher: Page, tid: str) -> None:
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    teacher.route(STRUCTURE, lambda route: held.append(route), times=1)
    pick(teacher, WRONG)
    wait_for(teacher, lambda: held)
    base = f"{WEB_URL}/api/tests/{tid}"
    pdf = {"content-type": "application/pdf"}
    assert teacher.request.put(f"{base}/key-source", data=KEY_PDF, headers=pdf).ok
    assert teacher.request.post(f"{base}/key/import").ok
    land(teacher, held[0])
    assert answers(teacher, tid)[2][:2] == (["B"], False)
    expect_right_answer(teacher)


@pytest.mark.e2e
def test_a_second_tab_wins_with_its_last_answer_but_it_needs_a_review(teacher: Page, tid: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    expect(question(teacher, 2)).to_be_visible()
    tab = teacher.context.new_page()
    tab.goto(f"{WEB_URL}/tests/{tid}/key")
    correct_question(tab, 3, "ash")
    tab.close()
    answer = typed(teacher)
    with confirmed_save(teacher):
        answer.fill("oak")
    expect(answer).to_have_value("oak")
    assert answers(teacher, tid)[3] == (["oak"], False, True)


# ---- #337: an answer that arrives while the teacher is in the box ----


def save_by_leaving(page: Page) -> None:
    with page.expect_response(lambda r: r.request.method == "PUT" and bool(ITEMS.search(r.url))) as saved:
        page.keyboard.press("Tab")
    assert saved.value.ok


@pytest.mark.e2e
@pytest.mark.parametrize("types", [True, False])
def test_step_3_reads_the_key_while_the_old_answer_is_selected(teacher: Page, tid: str, types: bool) -> None:
    """Step 3 opens with the answer it knew before the one just saved in step 2."""
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    expect(typed(teacher)).to_have_value("moss")
    teacher.route(KEY, lambda route: held.append(route))
    with confirmed_save(teacher):
        typed(teacher).fill("fern")
    leave(teacher)
    box = teacher.get_by_label("Đáp án câu 3")
    expect(box).to_have_value("moss")
    box.select_text()
    wait_for(teacher, lambda: held)
    for route in held:
        land(teacher, route)
    teacher.unroute(KEY)
    if types:
        teacher.keyboard.type("ash")
        expect(box).to_have_value("ash")
        save_by_leaving(teacher)
    else:
        teacher.keyboard.press("Tab")
        teacher.wait_for_timeout(500)
    # Only looking at the old answer must not put it back.
    answer = "ash" if types else "fern"
    expect(box).to_have_value(answer)
    assert answers(teacher, tid)[3][0] == [answer]


@pytest.mark.e2e
@pytest.mark.parametrize(("before", "after"), [("a", "sh"), ("ash", ""), ("moss", "")])
def test_an_answer_typed_in_step_3_while_the_one_before_is_saved(
    teacher: Page, tid: str, before: str, after: str
) -> None:
    """The page hears that the first save arrived after `before` was typed. "moss" was there before both."""
    held: list[tuple[Route, APIResponse]] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    teacher.route(ITEMS, lambda route: held.append((route, route.fetch())), times=1)
    box = teacher.get_by_label("Đáp án câu 3")
    box.fill("fern")
    box.press("Tab")
    wait_for(teacher, lambda: held)
    box.select_text()
    teacher.keyboard.type(before)
    if before == "moss":
        teacher.keyboard.press("Tab")
    [(route, response)] = held
    route.fulfill(response=response)
    teacher.wait_for_timeout(300)
    if before != "moss":
        teacher.keyboard.type(after)
        teacher.keyboard.press("Tab")
    teacher.wait_for_timeout(500)
    expect(box).to_have_value(before + after)
    assert answers(teacher, tid)[3][0] == [before + after]


@pytest.mark.e2e
def test_step_2_learns_a_correction_while_the_old_answer_is_selected(teacher: Page, tid: str) -> None:
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    with lost_save(teacher, arrives=False):
        typed(teacher).fill("fern")
    leave(teacher)
    correct_question(teacher, 3, "ash")
    teacher.route(STRUCTURE, lambda route: held.append(route), times=1)
    reopen(teacher)
    wait_for(teacher, lambda: held)
    expect(typed(teacher)).to_have_value("fern")
    typed(teacher).select_text()
    land(teacher, held[0])
    with confirmed_save(teacher):
        teacher.keyboard.type("oak")
    expect(typed(teacher)).to_have_value("oak")
    assert answers(teacher, tid)[3] == (["oak"], True, False)


# ---- #261: slow saves of step 3, approving what step 3 shows, and questions that moved ----


def fill_and_leave(page: Page, number: int, answer: str) -> None:
    box = page.get_by_label(f"Đáp án câu {number}")
    box.fill(answer)
    box.press("Tab")


def approve(page: Page, number: int) -> Locator:
    button = page.get_by_role("button", name=re.compile(f"^Duyệt câu {number}$"))
    button.click()
    return button


def approve_all(page: Page) -> None:
    page.get_by_role("button", name="Duyệt các câu không gắn cờ").click()


def slow_pick(page: Page, tid: str) -> Route:
    """A is picked for question 2 and is on its way. Step 3 still shows B, not approved."""
    held: list[Route] = []
    page.goto(f"{WEB_URL}/tests/{tid}/structure")
    page.route(STRUCTURE, lambda route: held.append(route), times=1)
    pick(page, WRONG)
    wait_for(page, lambda: held)
    leave(page)
    expect(page.get_by_label("Đáp án câu 2")).to_have_value("B")
    return held[0]


@pytest.mark.e2e
@pytest.mark.parametrize("approved", [False, True])
def test_the_first_of_two_corrections_lands_last(teacher: Page, tid: str, approved: bool) -> None:
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    teacher.route(ITEMS, lambda route: held.append(route), times=1)
    fill_and_leave(teacher, 3, "fern")
    wait_for(teacher, lambda: held)
    correct_question(teacher, 3, "ash")
    if approved:  # possible once the teacher comes back to the step
        reopen(teacher)
        leave(teacher)
        approve(teacher, 3)
        wait_for(teacher, lambda: answers(teacher, tid)[3][1])
    land(teacher, held[0])
    expect(teacher.get_by_label("Đáp án câu 3")).to_have_value("ash")
    assert answers(teacher, tid)[3] == (["ash"], approved, False)


@pytest.mark.e2e
def test_a_slow_correction_lands_after_a_newer_answer_of_step_2(teacher: Page, tid: str) -> None:
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    teacher.route(ITEMS, lambda route: held.append(route), times=1)
    fill_and_leave(teacher, 3, "fern")
    wait_for(teacher, lambda: held)
    reopen(teacher)
    with confirmed_save(teacher):
        typed(teacher).fill("ash")
    land(teacher, held[0])
    assert answers(teacher, tid)[3] == (["ash"], True, False)
    leave(teacher)
    expect(teacher.get_by_label("Đáp án câu 3")).to_have_value("ash")


@pytest.mark.e2e
@pytest.mark.parametrize("how", ["typed again", "approved", "typed again and approved"])
def test_the_answer_step_3_shows_beats_a_slow_save_of_step_2(teacher: Page, tid: str, how: str) -> None:
    held = slow_pick(teacher, tid)
    if how != "approved":
        teacher.get_by_label("Đáp án câu 2").select_text()
        teacher.keyboard.type("B")
        save_by_leaving(teacher)
    if how != "typed again":
        approve(teacher, 2)
        wait_for(teacher, lambda: answers(teacher, tid)[2][1])
    now = (["B"], how != "typed again", False)
    assert answers(teacher, tid)[2] == now
    land(teacher, held)
    assert answers(teacher, tid)[2] == now
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("B")
    reopen(teacher)
    expect_right_answer(teacher)
    assert answers(teacher, tid)[2] == now


@pytest.mark.e2e
def test_approving_an_answer_after_the_other_one_landed_approves_neither(teacher: Page, tid: str) -> None:
    """The page has not heard of it: the answer to the save and the new key are both still on their way."""
    keys: list[Route] = []
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    teacher.route(STRUCTURE, lambda route: held.append(route), times=1)
    pick(teacher, WRONG)
    wait_for(teacher, lambda: held)
    teacher.route(KEY, lambda route: keys.append(route))
    leave(teacher)
    response = held[0].fetch()
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("B")
    assert answers(teacher, tid)[2] == (["A"], True, False)
    approve(teacher, 2)
    expect(teacher.get_by_role("alert")).to_have_text("Đáp án vừa thay đổi. Hãy xem lại rồi duyệt.")
    assert answers(teacher, tid)[2] == (["A"], False, False)
    held[0].fulfill(response=response)
    teacher.unroute(KEY)  # this also lets the held ones go
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("A")
    assert answers(teacher, tid)[2] == (["A"], False, False)


@pytest.mark.e2e
def test_approving_all_leaves_out_an_answer_still_being_saved(teacher: Page, tid: str) -> None:
    held = slow_pick(teacher, tid)
    correct_question(teacher, 3, "ash")
    approve_all(teacher)
    alert = teacher.get_by_role("alert")
    expect(alert).to_contain_text("Chưa duyệt câu 2: bạn vừa nhập đáp án khác ở bước Câu hỏi")
    wait_for(teacher, lambda: answers(teacher, tid)[3][1])
    shot(teacher, "261-skipped")
    assert answers(teacher, tid)[2] == (["B"], False, False)
    approve(teacher, 2)
    expect(alert).to_have_count(0)
    wait_for(teacher, lambda: answers(teacher, tid)[2][1])
    land(teacher, held)
    assert answers(teacher, tid)[2] == (["B"], True, False)


@pytest.mark.e2e
def test_approving_all_never_drops_a_slow_correction(teacher: Page, tid: str) -> None:
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/key")
    teacher.route(ITEMS, lambda route: held.append(route), times=1)
    fill_and_leave(teacher, 2, "A")
    wait_for(teacher, lambda: held)
    reopen(teacher)
    leave(teacher)
    approve_all(teacher)
    wait_for(teacher, lambda: answers(teacher, tid)[2] == (["B"], True, False))
    land(teacher, held[0])
    assert answers(teacher, tid)[2] == (["A"], False, False)


@pytest.mark.e2e
def test_an_answer_follows_a_question_that_moved_without_the_page_knowing(teacher: Page, tid: str) -> None:
    """Question 1 was deleted, but the answer to that save was lost: step 3 still lists three questions."""
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    with lost_save(teacher, arrives=True):
        question(teacher, 1).get_by_role("button", name="Xóa câu").click()
    leave(teacher)
    # The new key has none for question 1. Until it is there, the page shows the one from before.
    expect(teacher.get_by_label("Đáp án câu 1")).to_have_value("")
    assert [teacher.get_by_label(f"Đáp án câu {n}").input_value() for n in (2, 3)] == ["B", "moss"]
    fill_and_leave(teacher, 1, "TRUE")
    expect(teacher.get_by_role("alert")).to_contain_text("Câu này không còn trong đề")
    expect(teacher.get_by_label("Đáp án câu 3")).to_have_count(0)
    shot(teacher, "261-gone")
    assert answers(teacher, tid) == {1: (["B"], False, False), 2: (["moss"], True, False)}
    approve(teacher, 1)
    wait_for(teacher, lambda: answers(teacher, tid)[1][1])


@pytest.mark.e2e
def test_the_table_is_renumbered_after_a_correction_of_a_moved_question(teacher: Page, tid: str) -> None:
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    with lost_save(teacher, arrives=True):
        question(teacher, 1).get_by_role("button", name="Xóa câu").click()
    leave(teacher)
    correct_question(teacher, 3, "ash")
    expect(teacher.get_by_label("Đáp án câu 3")).to_have_count(0)
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("ash")
    assert answers(teacher, tid) == {1: (["B"], False, False), 2: (["ash"], False, False)}
