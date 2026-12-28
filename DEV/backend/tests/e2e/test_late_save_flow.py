"""#237 in a real browser: a save that lands after a newer one neither undoes it nor shows on the page."""

import re
from collections.abc import Callable

import pytest
from playwright.sync_api import Page, Route, expect
from test_keep_review_state_flow import (
    FLAGGED,
    RIGHT,
    STRUCTURE,
    WRONG,
    answers,
    confirmed_save,
    pick,
    question,
    state,
)
from test_keep_review_state_flow import teacher as teacher  # noqa: PLC0414
from test_keep_review_state_flow import tid as tid  # noqa: PLC0414
from test_m1 import WEB_URL
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api

PROMPT = "Đề câu hỏi"


def wait_for(page: Page, done: Callable[[], object]) -> None:
    for _ in range(100):
        if done():
            return
        page.wait_for_timeout(50)
    raise AssertionError("nothing happened")


def leave(page: Page) -> None:
    page.get_by_role("link", name="3. Duyệt đáp án").click()
    expect(page.get_by_label("Đáp án câu 2")).to_be_visible()


def reopen(page: Page) -> None:
    page.get_by_role("link", name=re.compile("^2")).click()
    expect(question(page, 2)).to_be_visible()


def correct_in_step_3(page: Page, answer: str) -> None:
    box = page.get_by_label("Đáp án câu 2")
    box.fill(answer)
    with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/key/items")) as saved:
        box.press("Tab")
    assert saved.value.ok


def expect_right_answer(page: Page) -> None:
    picked = question(page, 2).get_by_role("button", name=RIGHT)
    expect(picked).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("alert")).to_have_count(0)


def hold_a_wrong_pick(page: Page, tid: str) -> Route:
    """The save of a wrong pick is still on its way to the server; then the right one is picked."""
    held: list[Route] = []
    page.goto(f"{WEB_URL}/tests/{tid}/structure")
    page.route(STRUCTURE, lambda route: held.append(route), times=1)
    pick(page, WRONG)
    wait_for(page, lambda: held)
    pick(page, RIGHT)
    return held[0]


def land(page: Page, route: Route) -> None:
    response = route.fetch()
    assert response.ok, response.text()
    route.fulfill(response=response)
    page.wait_for_timeout(300)


@pytest.mark.e2e
def test_an_old_save_lands_after_the_step_was_reopened(teacher: Page, tid: str) -> None:
    late = hold_a_wrong_pick(teacher, tid)
    with confirmed_save(teacher):
        leave(teacher)
    reopen(teacher)
    land(teacher, late)
    expect_right_answer(teacher)
    assert answers(teacher, tid)[2] == (["B"], True, False)
    with confirmed_save(teacher):
        question(teacher, 3).get_by_label(PROMPT).fill("They only eat ___.")
    expect_right_answer(teacher)
    assert answers(teacher, tid)[2] == (["B"], True, False)
    assert state(teacher, tid)[1] == FLAGGED


@pytest.mark.e2e
def test_an_old_save_lands_before_the_step_is_reopened(teacher: Page, tid: str) -> None:
    late = hold_a_wrong_pick(teacher, tid)
    with confirmed_save(teacher):
        leave(teacher)
    land(teacher, late)
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("B")
    reopen(teacher)
    expect_right_answer(teacher)
    assert answers(teacher, tid)[2] == (["B"], True, False)


@pytest.mark.e2e
@pytest.mark.parametrize("repeat", ["running", "landed", "lost"])
@pytest.mark.parametrize("edit", ["new text", "new question"])
def test_the_answer_to_an_old_save_keeps_edits_a_newer_save_still_carries(
    teacher: Page, tid: str, edit: str, repeat: str
) -> None:
    """The same edits are sent twice, by the step and by the step reopened. Only the first is answered."""

    def expect_edit() -> None:
        if edit == "new text":
            expect(question(teacher, 1).get_by_label(PROMPT)).to_have_value("Zorbs fly.")
        else:
            expect(question(teacher, 4).get_by_label("Đáp án câu hỏi 4")).to_have_value("fern")

    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    before = answers(teacher, tid)
    saves: list[Route] = []
    loads: list[Route] = []
    holding = True
    detail = re.compile(rf"/api/tests/{tid}$")
    teacher.route(STRUCTURE, lambda route: saves.append(route) if holding else route.continue_())
    if edit == "new text":
        question(teacher, 1).get_by_label(PROMPT).fill("Zorbs fly.")
    else:
        teacher.get_by_role("button", name="Thêm câu hỏi").click()
        question(teacher, 4).get_by_label("Đáp án câu hỏi 4").fill("fern")
    wait_for(teacher, lambda: saves)
    leave(teacher)
    reopen(teacher)
    expect_edit()
    leave(teacher)
    wait_for(teacher, lambda: len(saves) > 1)
    teacher.route(detail, lambda route: loads.append(route))
    if repeat == "lost":
        for route in saves[1:]:
            route.abort()
    land(teacher, saves[0])
    wait_for(teacher, lambda: loads)
    holding = False
    reopen(teacher)
    expect_edit()
    for route in loads:
        route.continue_()
    teacher.unroute(detail)
    if repeat == "landed":
        for route in saves[1:]:
            land(teacher, route)
    with confirmed_save(teacher):
        question(teacher, 3).get_by_label(PROMPT).fill("They only eat ___.")
    if repeat == "running":
        for route in saves[1:]:
            land(teacher, route)
    expect_edit()
    prompts = [q["prompt"] for q in api(teacher, "GET", f"/api/tests/{tid}")["sections"][0]["questions"]]
    assert prompts[2] == "They only eat ___."
    if edit == "new text":
        assert prompts[0] == "Zorbs fly."
        assert answers(teacher, tid) == before
    else:
        # The repeat made question 4 again under another id, so its answer needs a review: safe, not lost.
        assert answers(teacher, tid) == before | {4: (["fern"], repeat != "landed", False)}
    # Nothing is left to send: opening the step again saves nothing.
    sent: list[str] = []
    teacher.on("request", lambda r: sent.append(r.url) if r.method == "PUT" else None)
    leave(teacher)
    reopen(teacher)
    teacher.wait_for_timeout(1500)
    assert sent == []
    teacher.unroute(STRUCTURE)


@pytest.mark.e2e
@pytest.mark.parametrize("repeat", ["running", "lost"])
def test_a_correction_in_step_3_survives_reopening_the_step(teacher: Page, tid: str, repeat: str) -> None:
    """The step sent its edits twice and only the first save was answered. Then the answer was corrected."""
    saves: list[Route] = []
    holding = True
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    teacher.route(STRUCTURE, lambda route: saves.append(route) if holding else route.continue_())
    pick(teacher, WRONG)
    wait_for(teacher, lambda: saves)
    leave(teacher)
    reopen(teacher)
    leave(teacher)
    wait_for(teacher, lambda: len(saves) > 1)
    land(teacher, saves[0])
    if repeat == "lost":
        for route in saves[1:]:
            route.abort()
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("A")
    correct_in_step_3(teacher, "B")
    holding = False
    reopen(teacher)
    expect_right_answer(teacher)
    teacher.wait_for_timeout(1500)
    assert answers(teacher, tid)[2][0] == ["B"]
    with confirmed_save(teacher):
        question(teacher, 3).get_by_label(PROMPT).fill("They only eat ___.")
    if repeat == "running":
        for route in saves[1:]:
            land(teacher, route)
    expect_right_answer(teacher)
    assert answers(teacher, tid)[2][0] == ["B"]
    teacher.unroute(STRUCTURE)


@pytest.mark.e2e
def test_an_old_save_lands_after_a_correction_in_step_3(teacher: Page, tid: str) -> None:
    held: list[Route] = []
    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    teacher.route(STRUCTURE, lambda route: held.append(route), times=1)
    pick(teacher, WRONG)
    wait_for(teacher, lambda: held)
    question(teacher, 3).get_by_label(PROMPT).fill("They only eat ___.")
    with confirmed_save(teacher):
        leave(teacher)
    expect(teacher.get_by_label("Đáp án câu 2")).to_have_value("A")
    correct_in_step_3(teacher, "B")
    land(teacher, held[0])
    assert answers(teacher, tid)[2][0] == ["B"]
    reopen(teacher)
    expect_right_answer(teacher)
    with confirmed_save(teacher):
        question(teacher, 3).get_by_label(PROMPT).fill("They all eat ___.")
    assert answers(teacher, tid)[2][0] == ["B"]


@pytest.mark.e2e
def test_an_old_save_lands_after_a_newer_one_was_lost(teacher: Page, tid: str) -> None:
    late = hold_a_wrong_pick(teacher, tid)
    lost: list[str] = []

    def drop(route: Route) -> None:
        if lost:
            return route.continue_()
        lost.append(route.request.url)
        return route.abort()

    # Kept until the end: Playwright lets every held request go once no handler is left.
    teacher.route(STRUCTURE, drop)
    leave(teacher)
    wait_for(teacher, lambda: lost)
    land(teacher, late)
    assert answers(teacher, tid)[2][0] == ["A"]  # all the server ever got
    with confirmed_save(teacher):
        reopen(teacher)
        expect_right_answer(teacher)
    assert answers(teacher, tid)[2] == (["B"], True, False)
    teacher.unroute(STRUCTURE)


@pytest.mark.e2e
def test_a_reloaded_page_and_a_second_tab_keep_saving(teacher: Page, tid: str) -> None:
    def write(page: Page, text: str) -> None:
        with confirmed_save(page):
            question(page, 3).get_by_label(PROMPT).fill(text)
        stored = api(teacher, "GET", f"/api/tests/{tid}")["sections"][0]["questions"][2]["prompt"]
        assert stored == text

    teacher.goto(f"{WEB_URL}/tests/{tid}/structure")
    write(teacher, "One ___.")
    write(teacher, "Two ___.")
    teacher.reload()
    write(teacher, "Three ___.")
    tab = teacher.context.new_page()
    tab.goto(f"{WEB_URL}/tests/{tid}/structure")
    write(tab, "Four ___.")
    write(teacher, "Five ___.")
    write(tab, "Six ___.")
    tab.close()
