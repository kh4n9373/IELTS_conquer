"""Teacher statistics for an assignment, in a real browser. Every name and answer here is invented."""

import os
import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright
from test_causes_flow import cause, expect_cause
from test_comments_flow import WIDTHS
from test_m1 import WEB_URL
from test_m1 import (
    servers as servers,  # noqa: PLC0414  (reused fixture: API with in-memory files + web dev server)
)
from test_m3_flow import KEY_PREFIX, publish, seed, start, student_page
from test_m3_room import api

SHOTS = os.environ.get("STATS_SHOTS")  # a folder to save screenshots into, when set


@pytest.fixture(scope="module")
def browser(servers: None) -> Any:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


def answer(page: Any, picks: list[str | None], flags: set[int]) -> None:
    attempt = start(page)
    token = api(page, "POST", f"/api/attempts/{attempt}/claim")["writerToken"]
    items = [
        {"number": n, "value": v, "markedForReview": n in flags, "seq": n}
        for n, v in enumerate(picks, 1)
        if v is not None
    ]
    api(page, "PUT", f"/api/attempts/{attempt}/answers", {"writerToken": token, "items": items})
    api(page, "POST", f"/api/attempts/{attempt}/submit", {"writerToken": token})


def key(n: int) -> str:
    return f"{KEY_PREFIX}{n}"


@pytest.mark.e2e
def test_teacher_sees_class_question_and_student_stats(browser: Browser) -> None:
    names = ["stats-a@test.local", "stats-b@test.local", "stats-c@test.local"]
    teacher, class_id = seed(browser, "stats-teacher@test.local", names)
    publish(teacher, class_id, sizes=[3, 3, 3], test_type="course", minutes=30)
    plans: list[tuple[list[str | None], set[int]]] = [
        ([key(n) for n in range(1, 9)] + ["trap"], {9}),
        ([key(1), key(2), key(3), key(4), "trap", key(6), key(7), "nope", "trap"], {5, 8}),
        ([key(1), "trap", key(3), key(4), "trap", None, None, None, None], {2}),
    ]
    for email, (picks, flags) in zip(names, plans, strict=True):
        answer(student_page(browser, email), picks, flags)

    assignment = api(teacher, "GET", "/api/assignments")[0]
    teacher.goto(f"{WEB_URL}/assignments/{assignment['id']}")
    tabs = teacher.get_by_role("navigation", name="Thống kê bài giao")
    expect(tabs).to_be_visible()
    expect(teacher.get_by_text("Điểm trung bình", exact=True)).to_be_visible()
    dot = teacher.get_by_label(re.compile(r" · 8/9 câu · 89%$"))
    dot.hover()
    expect(dot).to_be_visible()
    expect(teacher.get_by_role("heading", name="Bẫy nhiều bạn cùng mắc")).to_be_visible()
    expect(teacher.get_by_text("2/3 chọn “trap”")).to_have_count(2)
    shot(teacher, "1-overview")

    tabs.get_by_role("button", name="Từng câu hỏi").click()
    expect(teacher.get_by_role("heading", name="Câu 9")).to_be_visible()  # hardest first
    expect(teacher.get_by_role("heading", name="Độ khó từng câu")).to_be_visible()
    shot(teacher, "2-questions")

    tabs.get_by_role("button", name="Từng học viên").click()
    expect(teacher.get_by_role("heading", name="Kết quả bài làm")).to_be_visible()
    expect(teacher.get_by_role("heading", name="Câu sai: lỗi riêng hay lỗi chung?")).to_be_visible()
    expect(teacher.get_by_text("Sure and right")).to_have_count(0)
    shot(teacher, "3-student")


@pytest.mark.e2e
def test_teacher_tags_causes_and_sees_the_counts(browser: Browser) -> None:
    emails = [f"cz-{c}@test.local" for c in "abcde"]
    teacher, class_id = seed(browser, "cz-teacher@test.local", emails)
    publish(teacher, class_id, sizes=[3, 3, 3], test_type="course", minutes=30)
    right = [key(n) for n in range(1, 10)]
    attempts = []
    for i, email in enumerate(emails):  # the first misses 8 and leaves 9 blank, the others miss 9
        page = student_page(browser, email)
        answer(page, [*right[:7], "nope", None] if i == 0 else [*right[:8], "nope"], set())
        attempts.append(api(page, "GET", "/api/my/assignments")[0]["latestAttemptId"])
    aid = api(teacher, "GET", "/api/assignments")[0]["id"]
    block = teacher.locator(".st-card").filter(
        has=teacher.get_by_role("heading", name="Câu sai theo nguyên nhân")
    )
    row = block.get_by_role("listitem")

    def tag(attempt: str, number: int, code: str) -> None:
        api(teacher, "PUT", f"/api/attempts/{attempt}/causes/{number}", {"cause": code})

    # Nothing tagged: guidance, no chart. It leads to a student who still has work left.
    teacher.goto(f"{WEB_URL}/assignments/{aid}")
    expect(block).to_contain_text("0/6 câu sai đã gắn")
    expect(block).to_contain_text("Chưa gắn nguyên nhân cho câu nào")
    expect(row).to_have_count(0)
    shot_causes(teacher, "z-none")
    block.get_by_role("link", name="Mở tab Từng học viên").click()
    expect(teacher.get_by_role("heading", name="Kết quả bài làm")).to_be_visible()

    # Tag one on the page, go back, and the numbers follow.
    teacher.goto(f"{WEB_URL}/assignments/{aid}/attempts/{attempts[0]}")
    cause(teacher, 9, "Bẫy đề").click()
    expect_cause(teacher, 9, "Bẫy đề")
    teacher.goto(f"{WEB_URL}/assignments/{aid}")
    expect(block).to_contain_text("1/6 câu sai đã gắn")
    expect(row).to_have_count(1)
    expect(row).to_contain_text(re.compile(r"Bẫy đề\s*1 câu.*: câu 9$"))

    # Only the first student has work left: "Gắn tiếp" opens that one.
    for attempt in attempts[1:]:
        tag(attempt, 9, "paraphrase")
    tag(attempts[1], 9, "trap")  # changed
    teacher.reload()
    expect(block).to_contain_text("5/6 câu sai đã gắn")
    expect(row).to_contain_text([re.compile("Paraphrase.*3 câu"), re.compile("Bẫy đề.*2 câu")])
    shot_causes(teacher, "z-part")
    block.get_by_role("link", name="Gắn tiếp 1 câu").click()
    picked = teacher.get_by_role("group", name="Chọn học viên").locator("[aria-pressed=true]")
    expect(picked).to_contain_text("7/9")
    teacher.go_back()

    # All tagged with one cause: three students, the rest on demand.
    for attempt in attempts:
        tag(attempt, 9, "time")
    tag(attempts[0], 8, "time")
    teacher.reload()
    expect(block).to_contain_text("6/6 câu sai đã gắn")
    expect(block.get_by_role("link", name=re.compile("^Gắn tiếp"))).to_have_count(0)
    expect(row).to_contain_text([re.compile("6 câu[^:]*: câu 8, 9")])  # most questions first
    expect(row.get_by_role("link")).to_have_count(3)
    shot_causes(teacher, "z-full")
    row.get_by_role("button", name="và 2 học viên khác").click()
    expect(row.get_by_role("link")).to_have_count(5)
    shot_causes(teacher, "z-open")
    row.get_by_role("button", name="Thu gọn").click()
    expect(row.get_by_role("link")).to_have_count(3)

    # Cleared: gone from the count after a reload.
    api(teacher, "DELETE", f"/api/attempts/{attempts[0]}/causes/8", None, 204)
    teacher.reload()
    expect(block).to_contain_text("5/6 câu sai đã gắn")
    expect(row).to_contain_text([re.compile("Thiếu thời gian.*5 câu")])


@pytest.mark.e2e
def test_one_student_class_shows_no_name_and_nothing_wrong_shows_no_block(browser: Browser) -> None:
    teacher, class_id = seed(browser, "cz1-teacher@test.local", ["cz1-a@test.local"])
    publish(
        teacher, class_id, sizes=[3, 3, 3], test_type="course", minutes=30, max_attempts=2, mode="practice"
    )
    page = student_page(browser, "cz1-a@test.local")
    right: list[str | None] = [key(n) for n in range(1, 10)]
    answer(page, right, set())
    aid = api(teacher, "GET", "/api/assignments")[0]["id"]
    teacher.goto(f"{WEB_URL}/assignments/{aid}")
    expect(teacher.get_by_text("Điểm trung bình", exact=True)).to_be_visible()
    title = teacher.get_by_role("heading", name="Câu sai theo nguyên nhân")
    expect(title).to_have_count(0)

    answer(page, [*right[:7], "nope", "nope"], set())
    attempt = api(page, "GET", "/api/my/assignments")[0]["latestAttemptId"]
    api(teacher, "PUT", f"/api/attempts/{attempt}/causes/9", {"cause": "vocabulary"})
    teacher.reload()
    expect(title).to_be_visible()
    row = teacher.locator(".cz-rows").get_by_role("listitem")
    expect(row).to_contain_text([re.compile("Từ vựng.*1 câu.*câu 9")])
    expect(row.get_by_role("link")).to_have_count(0)
    expect(teacher.get_by_role("link", name="Gắn tiếp 1 câu")).to_be_visible()
    shot_causes(teacher, "z-one")


@pytest.mark.e2e
def test_first_graded_student_of_a_larger_class_is_named(browser: Browser) -> None:
    emails = [f"cz3-{c}@test.local" for c in "abc"]
    teacher, class_id = seed(browser, "cz3-teacher@test.local", emails)
    publish(teacher, class_id, sizes=[3, 3, 3], test_type="course", minutes=30)
    page = student_page(browser, emails[0])
    answer(page, [*(key(n) for n in range(1, 8)), "nope", "nope"], set())
    attempt = api(page, "GET", "/api/my/assignments")[0]["latestAttemptId"]
    for n in (8, 9):
        api(teacher, "PUT", f"/api/attempts/{attempt}/causes/{n}", {"cause": "trap"})
    aid = api(teacher, "GET", "/api/assignments")[0]["id"]
    student = next(s for s in api(teacher, "GET", f"/api/assignments/{aid}")["students"] if s["attempts"])
    teacher.goto(f"{WEB_URL}/assignments/{aid}")
    row = teacher.locator(".cz-rows").get_by_role("listitem")
    expect(row).to_contain_text([re.compile("Bẫy đề.*2 câu.*: câu 8, 9$")])
    row.get_by_role("link", name=student["name"], exact=True).click()
    expect(teacher).to_have_url(re.compile(rf"tab=students&s={student['id']}$"))


def shot_causes(page: Page, name: str) -> None:
    """The cause block must fit every width in both languages. Saves pictures when asked."""
    block = page.locator(".st-card").filter(has=page.locator(".cz-sum"))
    for language in ("English", "Tiếng Việt"):
        page.get_by_role("button", name=language, exact=True).first.click()
        for label, width, height in WIDTHS:
            page.set_viewport_size({"width": width, "height": height})
            box = block.bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, f"{name} {language} {label}"
            spill = block.evaluate(
                """e => { const right = e.getBoundingClientRect().right;
                   return [...e.querySelectorAll('*')].filter(x => x.getBoundingClientRect().right > right)
                     .map(x => x.className || x.tagName); }"""
            )
            assert spill == [], f"{name} {language} {label}"
            if SHOTS:
                page.wait_for_timeout(1000)
                block.screenshot(path=str(Path(SHOTS) / f"{name}-{language[:2]}-{label}.png"))
    page.set_viewport_size({"width": 1280, "height": 720})


def shot(page: Any, name: str) -> None:
    if SHOTS:
        page.wait_for_timeout(1500)  # let the entrance animation finish
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"), full_page=True)
