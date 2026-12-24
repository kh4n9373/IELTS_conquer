"""A teacher tags the main cause of a wrong answer and the student reads it at that question. All invented."""

import re
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route, expect
from test_comments_flow import (
    browser as browser,  # noqa: PLC0414  (reused fixture)
)
from test_comments_flow import (
    card,
    explained,
    open_attempt,
    shot,
    shot_dialog,
    two_attempts,
    type_draft,
    write,
)
from test_m1 import WEB_URL
from test_m1 import (
    servers as servers,  # noqa: PLC0414  (reused fixture: API with in-memory files + web dev server)
)
from test_m3_flow import publish, seed, start, student_page, submit
from test_m3_room import api

LABELS = ["Từ vựng", "Paraphrase", "Bẫy đề", "Ngữ pháp", "Thiếu thời gian", "Chính tả"]


def cause(page: Page, number: int, name: str) -> Any:
    return card(page, number).get_by_role("radio", name=name, exact=True)


def expect_cause(page: Page, number: int, name: str | None) -> None:
    """Exactly this cause is on, saved, and no error shows."""
    for label in LABELS:
        expect(cause(page, number, label)).to_be_checked(checked=label == name)
    expect(card(page, number).get_by_role("button", name="Bỏ chọn")).to_have_count(1 if name else 0)
    expect(card(page, number).get_by_text("Đang lưu…")).to_have_count(0)
    expect(card(page, number).get_by_role("alert")).to_have_count(0)


def stored(page: Page, attempt: str) -> dict[int, str]:
    items = api(page, "GET", f"/api/attempts/{attempt}/review")["items"]
    return {i["number"]: i["cause"] for i in items if i["cause"]}


def hold(page: Page) -> list[Route]:
    held: list[Route] = []
    page.route("**/causes/*", lambda r: held.append(r))
    return held


def click_held(page: Page, held: list[Route], target: Any) -> Route:
    count = len(held)
    with page.expect_request("**/causes/*"):
        target.click()
    page.wait_for_timeout(100)
    assert len(held) == count + 1
    return held[-1]


def show(page: Page, name: str) -> None:
    page.get_by_role("button", name=re.compile(f"^{name}")).click()
    expect(card(page, 8)).to_have_count(0 if name == "Bỏ trống" else 1)


@pytest.mark.e2e
def test_teacher_tags_a_cause_and_the_student_reads_it_at_the_question(browser: Browser) -> None:
    emails = ["cause-a@test.local", "cause-b@test.local"]
    teacher, class_id = seed(browser, "cause-teacher@test.local", emails)
    publish(teacher, class_id, sizes=[5, 5, 5], test_type="course", minutes=30)
    student, other = student_page(browser, emails[0]), student_page(browser, emails[1])
    attempt = start(student)
    submit(student, attempt, correct=11, wrong=3)  # 12 to 14 wrong, 15 blank
    assignment = api(teacher, "GET", "/api/assignments")[0]["id"]
    teacher.goto(f"{WEB_URL}/assignments/{assignment}?tab=students")
    teacher.get_by_role("link", name="Nhận xét bài này").click()

    # Picking saves at once, another pick replaces it, and all of it survives a reload.
    expect(card(teacher, 13).get_by_text("Chọn một, lưu ngay")).to_be_visible()
    cause(teacher, 13, "Bẫy đề").click()
    expect_cause(teacher, 13, "Bẫy đề")
    cause(teacher, 13, "Paraphrase").click()
    expect_cause(teacher, 13, "Paraphrase")
    cause(teacher, 15, "Thiếu thời gian").click()
    expect_cause(teacher, 15, "Thiếu thời gian")
    write(teacher, 14, "Đọc lại đoạn hai.")
    write(teacher, 15, "Chừa hai phút cuối cho câu trống.")
    expect_cause(teacher, 15, "Thiếu thời gian")
    teacher.reload()
    expect_cause(teacher, 13, "Paraphrase")
    expect_cause(teacher, 14, None)
    assert stored(teacher, attempt) == {13: "paraphrase", 15: "time"}

    # Clearing. The keyboard stays in the group; arrows move without saving, Space picks.
    cause(teacher, 12, "Chính tả").click()
    expect_cause(teacher, 12, "Chính tả")
    card(teacher, 12).get_by_role("button", name="Bỏ chọn").press("Enter")
    expect(card(teacher, 12).get_by_text("Đã bỏ nguyên nhân")).to_be_visible()
    expect_cause(teacher, 12, None)
    expect(cause(teacher, 12, "Chính tả")).to_be_focused()
    teacher.keyboard.press("ArrowRight")
    expect(cause(teacher, 12, "Từ vựng")).to_be_focused()
    teacher.keyboard.press("ArrowLeft")
    teacher.keyboard.press("ArrowUp")
    expect(cause(teacher, 12, "Thiếu thời gian")).to_be_focused()
    expect_cause(teacher, 12, None)
    assert 12 not in stored(teacher, attempt)
    teacher.keyboard.press("Space")
    expect_cause(teacher, 12, "Thiếu thời gian")
    expect(cause(teacher, 12, "Thiếu thời gian")).to_be_focused()
    card(teacher, 12).get_by_role("button", name="Bỏ chọn").click()
    expect_cause(teacher, 12, None)

    # A right answer has no cause. The names are there in English too.
    teacher.get_by_role("button", name=re.compile("^Tất cả")).click()
    expect(card(teacher, 1).get_by_role("button", name="Viết nhận xét")).to_be_visible()
    expect(card(teacher, 1).get_by_role("radiogroup")).to_have_count(0)
    teacher.get_by_role("button", name=re.compile("^Sai")).click()
    teacher.get_by_role("button", name="English", exact=True).first.click()
    names = ["Vocabulary", "Paraphrasing", "Trap", "Grammar", "Ran out of time", "Spelling"]
    assert teacher.get_by_role("radiogroup").first.get_by_role("radio").all_inner_texts() == names
    teacher.get_by_role("button", name="Tiếng Việt", exact=True).first.click()

    # Nothing for the student before the release, then each cause at its own question.
    pending = api(student, "GET", f"/api/attempts/{attempt}/review")
    assert set(pending) == {"released", "status", "expectedAt", "testTitle", "submittedAt"}
    submit(other, start(other), correct=1)
    teacher.route("**/api/attempts/*/review", explained)
    teacher.reload()
    expect(teacher.get_by_text("Kết quả đã công bố")).to_be_visible()
    shot(teacher, "c-grade")
    student.route("**/api/attempts/*/review", explained)
    student.goto(f"{WEB_URL}/results/{attempt}/review")
    expect(card(student, 13)).to_contain_text("Giáo viên gắn nguyên nhân chính Paraphrase")
    expect(card(student, 15).get_by_role("region", name="Nhận xét của giáo viên")).to_contain_text(
        "Nguyên nhân chính Thiếu thời gian"
    )
    expect(card(student, 14)).to_contain_text("Đọc lại đoạn hai.")
    for number in (12, 14):
        expect(card(student, number)).not_to_contain_text("guyên nhân")
    expect(student.get_by_role("radio")).to_have_count(0)
    text = card(student, 13).inner_text()
    assert text.index("Paraphrase") < text.index("AI-WHY")
    shot(student, "c-review")

    # Deleting the comment leaves the cause, and says so.
    card(teacher, 15).get_by_role("button", name="Xóa nhận xét câu 15").click()
    expect(teacher.get_by_role("dialog")).to_contain_text("Nguyên nhân đã gắn vẫn giữ nguyên.")
    teacher.get_by_role("dialog").get_by_role("button", name="Xóa nhận xét").click()
    expect(card(teacher, 15).get_by_role("button", name="Viết nhận xét")).to_be_visible()
    expect_cause(teacher, 15, "Thiếu thời gian")
    student.reload()
    expect(card(student, 15)).to_contain_text("Giáo viên gắn nguyên nhân chính Thiếu thời gian")


@pytest.mark.e2e
def test_cause_state_survives_filters_and_failures_go_back(browser: Browser) -> None:
    teacher, a, _b = two_attempts(browser, "keep")
    open_attempt(teacher, "7/10")  # 8 and 9 wrong, 10 blank
    held = hold(teacher)

    # Fails with nothing saved before.
    click_held(teacher, held, cause(teacher, 8, "Ngữ pháp")).fulfill(
        status=500, json={"error": "internal_error"}
    )
    alert = card(teacher, 8).get_by_role("alert")
    expect(alert).to_contain_text("Câu này vẫn chưa gắn nguyên nhân nào.")
    expect(cause(teacher, 8, "Ngữ pháp")).not_to_be_checked()
    click_held(teacher, held, cause(teacher, 8, "Bẫy đề")).continue_()
    expect_cause(teacher, 8, "Bẫy đề")

    # Still saving after a filter change: locked, with the new choice on. Other questions stay free.
    change = click_held(teacher, held, cause(teacher, 8, "Paraphrase"))
    show(teacher, "Bỏ trống")
    show(teacher, "Sai")
    expect(cause(teacher, 8, "Paraphrase")).to_be_checked()
    expect(cause(teacher, 8, "Từ vựng")).to_be_disabled()
    expect(card(teacher, 8).get_by_text("Đang lưu…")).to_be_visible()
    cause(teacher, 8, "Từ vựng").click(force=True)
    teacher.wait_for_timeout(100)
    assert len(held) == 3
    shot(teacher, "c-saving")
    write(teacher, 8, "Viết trong lúc đang lưu.")
    expect(cause(teacher, 8, "Paraphrase")).to_be_checked()
    click_held(teacher, held, cause(teacher, 9, "Chính tả")).continue_()
    expect_cause(teacher, 9, "Chính tả")

    # Fails out of sight: the saved choice is back on return, with the error.
    show(teacher, "Bỏ trống")
    with teacher.expect_response("**/causes/8"):
        change.fulfill(status=500, json={"error": "internal_error"})
    show(teacher, "Sai")
    expect(alert).to_contain_text("Câu này vẫn đang gắn “Bẫy đề”.")
    expect(cause(teacher, 8, "Bẫy đề")).to_be_checked()
    expect(cause(teacher, 8, "Paraphrase")).not_to_be_checked()
    expect(card(teacher, 8).locator(".fb-text")).to_have_text("Viết trong lúc đang lưu.")
    shot(teacher, "c-failed")

    # A failed clear keeps the cause.
    clear = card(teacher, 8).get_by_role("button", name="Bỏ chọn")
    click_held(teacher, held, clear).fulfill(status=500, json={"error": "internal_error"})
    expect(alert).to_contain_text("Câu này vẫn đang gắn “Bẫy đề”.")
    expect(clear).to_be_visible()

    # The server saved but the answer got lost: no false error, and the page shows what is stored.
    lost = click_held(teacher, held, cause(teacher, 8, "Từ vựng"))
    lost.fetch()
    lost.abort()
    expect_cause(teacher, 8, "Từ vựng")
    # ... also when another save ends while the page is reading that question again.
    reads: list[Route] = []
    teacher.route("**/api/attempts/*/review", lambda r: reads.append(r) if not reads else r.continue_())
    slow = click_held(teacher, held, cause(teacher, 9, "Từ vựng"))
    lost = click_held(teacher, held, cause(teacher, 8, "Ngữ pháp"))
    lost.fetch()
    with teacher.expect_request("**/review"):
        lost.abort()
    slow.continue_()
    expect_cause(teacher, 9, "Từ vựng")
    expect_cause(teacher, 8, "Ngữ pháp")
    assert stored(teacher, a) == {8: "grammar", 9: "vocabulary"}


@pytest.mark.e2e
def test_a_lost_answer_is_unknown_until_the_page_can_read_again(browser: Browser) -> None:
    teacher, a, _b = two_attempts(browser, "lost")
    open_attempt(teacher, "7/10")  # 8 and 9 wrong, 10 blank
    held = hold(teacher)
    alert = card(teacher, 8).get_by_role("alert")
    unsure = "Chưa rõ thay đổi đã lưu hay chưa. Tải lại trang để xem."
    reviews = "**/api/attempts/*/review"

    def offline(route: Route) -> None:
        route.abort()

    # Stored, but the answer and the read after it are both lost.
    teacher.route(reviews, offline)
    lost = click_held(teacher, held, cause(teacher, 8, "Bẫy đề"))
    lost.fetch()
    lost.abort()
    expect(alert).to_have_text(unsure)
    # The answer to another question is not a new read of this one.
    click_held(teacher, held, cause(teacher, 9, "Chính tả")).continue_()
    expect_cause(teacher, 9, "Chính tả")
    expect(alert).to_have_text(unsure)
    shot(teacher, "u-unsure")
    teacher.get_by_role("button", name="English", exact=True).first.click()
    english = teacher.get_by_role("article").filter(has=teacher.get_by_text("Q 8", exact=True))
    expect(english.get_by_role("alert")).to_have_text(
        "We can’t tell if this change was saved. Reload the page to check."
    )
    teacher.get_by_role("button", name="Tiếng Việt", exact=True).first.click()
    teacher.unroute(reviews)
    teacher.reload()
    expect_cause(teacher, 8, "Bẫy đề")
    assert stored(teacher, a) == {8: "trap", 9: "spelling"}

    # Refused by the server: that is certain, even when the page cannot read again.
    teacher.route(reviews, offline)
    click_held(teacher, held, cause(teacher, 8, "Ngữ pháp")).fulfill(
        status=409, json={"error": "question_correct"}
    )
    expect(alert).to_have_text("Chưa đổi được nguyên nhân. Câu này vẫn đang gắn “Bẫy đề”.")
    expect(cause(teacher, 8, "Bẫy đề")).to_be_checked()
    click_held(teacher, held, cause(teacher, 9, "Ngữ pháp")).abort()
    expect(card(teacher, 9).get_by_role("alert")).to_have_text(unsure)

    # Never reached the server: unknown while the page reads again, then the truth.
    teacher.unroute(reviews)
    reads: list[Route] = []
    teacher.route(reviews, lambda r: reads.append(r))
    route = click_held(teacher, held, card(teacher, 8).get_by_role("button", name="Bỏ chọn"))
    with teacher.expect_request("**/review"):
        route.abort()
    expect(alert).to_have_text(unsure)
    reads[0].continue_()
    expect(alert).to_have_text("Chưa đổi được nguyên nhân. Câu này vẫn đang gắn “Bẫy đề”.")
    expect(card(teacher, 9).get_by_role("alert")).to_contain_text("Câu này vẫn đang gắn “Chính tả”.")

    # The question about leaving does not claim a loss either.
    teacher.unroute(reviews)
    click_held(teacher, held, cause(teacher, 9, "Ngữ pháp")).continue_()
    expect_cause(teacher, 9, "Ngữ pháp")
    teacher.route(reviews, offline)
    route = click_held(teacher, held, cause(teacher, 8, "Từ vựng"))
    teacher.get_by_role("link", name="Về thống kê").click()
    route.abort()
    dialog = teacher.get_by_role("dialog")
    expect(dialog).to_contain_text("Chưa rõ đã lưu hay chưa")
    expect(dialog).not_to_contain_text("sẽ mất")
    shot_dialog(teacher, "u-leave")


@pytest.mark.e2e
def test_leaving_while_a_cause_is_saved_asks_and_tells_the_truth(browser: Browser) -> None:
    teacher, a, b = two_attempts(browser, "leave")
    open_attempt(teacher, "7/10")
    teacher.get_by_role("link", name="Về thống kê").click()
    open_attempt(teacher, "6/10")
    held = hold(teacher)
    dialog = teacher.get_by_role("dialog")
    leave = teacher.get_by_role("link", name="Về thống kê")

    def cancel() -> None:
        dialog.get_by_role("button", name="Hủy").click()
        expect(dialog).to_have_count(0)
        expect(teacher).to_have_url(re.compile(f"/attempts/{b}"))

    # The save ends while the question is open (#90): it no longer warns of a loss.
    route = click_held(teacher, held, cause(teacher, 8, "Bẫy đề"))
    leave.click()
    expect(dialog).to_contain_text("Rời trang khi đang lưu?")
    route.continue_()
    expect(dialog).to_contain_text("Không còn gì chưa lưu.")
    expect(dialog).not_to_contain_text("sẽ mất")
    shot_dialog(teacher, "c-leave-saved")
    cancel()
    expect_cause(teacher, 8, "Bẫy đề")

    # It fails instead: the question says so.
    route = click_held(teacher, held, cause(teacher, 8, "Ngữ pháp"))
    leave.click()
    route.fulfill(status=500, json={"error": "internal_error"})
    expect(dialog).to_contain_text("Có thay đổi chưa lưu được")
    cancel()

    # The same for a comment, the case of #90.
    comments: list[Route] = []
    teacher.route("**/comments/*", lambda r: comments.append(r))
    type_draft(teacher, "Đọc lại đoạn hai.")
    with teacher.expect_request("**/comments/8"):
        card(teacher, 8).get_by_role("button", name="Lưu nhận xét").click()
    leave.click()
    expect(dialog).to_contain_text("Rời trang khi chưa lưu nhận xét?")
    comments[0].continue_()
    expect(dialog).not_to_contain_text("sẽ mất")
    cancel()

    # Reloading and signing out ask too, and staying keeps the session.
    route = click_held(teacher, held, cause(teacher, 8, "Từ vựng"))
    prompts: list[str] = []
    teacher.once("dialog", lambda d: (prompts.append(d.type), d.dismiss()))
    teacher.evaluate("location.reload()")
    teacher.wait_for_timeout(300)
    assert prompts == ["beforeunload"]
    teacher.locator(".top-user").click()
    teacher.get_by_role("menuitem", name="Đăng xuất").click()
    expect(dialog).to_contain_text("Rời trang khi đang lưu?")
    cancel()
    assert teacher.request.get(f"{WEB_URL}/api/me").status == 200

    # From B straight to A while B's cause is saved: it lands on B only.
    teacher.evaluate("history.go(-2)")
    dialog.get_by_role("button", name="Rời trang").click()
    expect(teacher.locator(".rev-score")).to_contain_text("7/10")
    expect_cause(teacher, 8, None)
    with teacher.expect_response("**/causes/8"):
        route.continue_()
    teacher.wait_for_timeout(200)
    expect_cause(teacher, 8, None)
    assert (stored(teacher, a), stored(teacher, b)) == ({}, {8: "vocabulary"})
    leave.click()
    expect(
        teacher.get_by_role("link", name="Nhận xét bài này")
    ).to_be_visible()  # nothing at risk, no question
