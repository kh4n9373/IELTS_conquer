"""#212 in a real browser: long options are saved, and one refused answer never stops the others."""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect, sync_playwright
from test_m1 import PASSWORD, WEB_URL, complete_setup, login
from test_m1 import servers as servers  # noqa: PLC0414
from test_m3_room import api, enter_room, field
from test_manual_flow import shot, teacher_page

OPTIONS = ["i. " + "Zorbs sleep under rivers. " * 11 + "Always.", "ii. " + "Moss and caves. " * 16 + "Never."]
NAMES = ("pick", "refused", "stuck", "time", "two", "submit", "again", "back", "wide", "phone")
STUDENTS = [f"long-{name}@test.local" for name in NAMES]
SAVED, UNSENT = "Đã lưu lúc", "Chưa gửi được 1 câu"
KEY = ["i", "moss", "caves", "river"]
RIGHT = [OPTIONS[0], *KEY[1:]]  # what the page sends: the whole option, 296 characters


@pytest.fixture(scope="module")
def browser(servers: None) -> Iterator[Browser]:
    """A published test, one matching question and three written ones, given to the class."""
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        teacher, class_id = teacher_page(browser, "long-teacher@test.local", STUDENTS)
        test = api(teacher, "POST", "/api/tests", {
            "title": "Đề lựa chọn dài", "sourceType": "self_authored", "testType": "course",
            "durationMinutes": 60, "authoring": "manual"}, 201)  # fmt: skip
        kinds = ["matching_headings"] + ["short_answer"] * 3
        questions = [
            {"number": n, "questionType": kind, "prompt": f"Prompt {n}",
             "options": OPTIONS if n == 1 else [], "answers": [KEY[n - 1]]}
            for n, kind in enumerate(kinds, 1)
        ]  # fmt: skip
        sections = [{"title": "Passage 1", "body": "Zorbs eat moss.", "questions": questions}]
        api(teacher, "PUT", f"/api/tests/{test['id']}/structure", {"sections": sections})
        items = [{"number": n, "answers": [key]} for n, key in enumerate(KEY, 1)]
        api(teacher, "POST", f"/api/tests/{test['id']}/key/review", {"items": items})
        api(teacher, "POST", f"/api/tests/{test['id']}/publish")
        now = datetime.now(UTC)
        # One assignment each, so no result waits for another student.
        for member in api(teacher, "GET", f"/api/classes/{class_id}")["members"]:
            api(teacher, "POST", "/api/assignments", {
                "testId": test["id"], "classId": class_id, "studentIds": [member["id"]],
                "opensAt": (now - timedelta(hours=1)).isoformat(), "maxAttempts": 1, "mode": "exam",
                "dueAt": (now + timedelta(hours=6)).isoformat(),
                "releasePolicy": "after_submit"}, 201)  # fmt: skip
        yield browser


def room(browser: Browser, name: str, context: BrowserContext | None = None) -> Page:
    page = (context or browser.new_context()).new_page()
    login(page, f"long-{name}@test.local", PASSWORD)
    expect(page).not_to_have_url(re.compile(r"/login"))
    if page.request.get(f"{WEB_URL}/api/me").json()["onboardedAt"] is None:
        complete_setup(page, "student")
    page.goto(f"{WEB_URL}/assignments")
    enter_room(page)
    expect(page.get_by_role("timer")).to_be_visible()
    return page


def saved(page: Page) -> dict[int, str]:
    attempt = re.search(r"[0-9a-f-]{36}", page.url)
    assert attempt
    return {a["number"]: a["value"] for a in api(page, "GET", f"/api/attempts/{attempt.group()}")["answers"]}


def refuse(page: Page, number: int) -> None:
    """Half an emoji: the server refuses it with a real 400."""
    page.locator(f"#exam-q{number}").evaluate("""(box) => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(box, 'bad \\ud83d');
      box.dispatchEvent(new Event('input', { bubbles: true }));
    }""")


def status(page: Page) -> Any:
    return page.get_by_role("status").first


def submit(page: Page) -> None:
    page.get_by_role("alertdialog").get_by_role("button", name="Nộp bài").click()


def score(page: Page, right: int) -> None:
    expect(page).to_have_url(re.compile(r"/results/"), timeout=20000)
    expect(page.get_by_text(re.compile(rf"\b{right}\s*/\s*4\b")).first).to_be_visible()


@pytest.mark.e2e
def test_a_long_option_and_every_later_answer_are_saved(browser: Browser) -> None:
    page = room(browser, "pick")
    page.locator("#exam-q1").select_option(OPTIONS[0])
    expect(status(page)).to_contain_text(SAVED)
    for n in (2, 3, 4):
        field(page, n).fill(KEY[n - 1])
    expect(status(page)).to_contain_text("Đang lưu")
    expect(status(page)).to_contain_text(SAVED)
    assert saved(page) == dict(enumerate(RIGHT, 1))
    page.reload()
    expect(page.locator("#exam-q1")).to_have_value(OPTIONS[0])
    page.get_by_role("button", name="Nộp bài").click()
    submit(page)
    score(page, 4)


@pytest.mark.e2e
@pytest.mark.parametrize(("name", "width", "height"), [("wide", 1280, 720), ("phone", 390, 700)])
def test_the_submit_dialog_covers_every_answer_box(
    browser: Browser, name: str, width: int, height: int
) -> None:
    """#221: a text box lay over the dialog and took the clicks meant for its buttons."""
    page = room(browser, name, browser.new_context(viewport={"width": width, "height": height}))
    page.get_by_role("button", name=re.compile("^Câu 3")).click()  # a phone shows one question at a time
    page.get_by_role("button", name=re.compile("^Nộp")).click()
    button = page.get_by_role("alertdialog").get_by_role("button", name="Nộp bài")
    expect(button).to_be_visible()
    shot(page, f"dialog-{name}")
    behind = button.evaluate("""(button) => {
      const veil = button.closest('.exam-veil');
      const sheet = document.querySelector('.exam-sheet');
      const top = (el) => {
        const r = el.getBoundingClientRect();
        return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      };
      const over = (a, b) => a.top < b.bottom && a.bottom > b.top && a.right > b.left && a.left < b.right;
      const target = button.getBoundingClientRect();
      const dialog = button.closest('.exam-dialog').getBoundingClientRect();
      const wrong = [];
      let dialogs = 0, buttons = 0;
      for (let y = 0; y <= sheet.scrollHeight - sheet.clientHeight; y += 10) {
        sheet.scrollTop = y;
        if (!button.contains(top(button))) wrong.push(`button at ${y}`);
        for (const box of sheet.querySelectorAll('input, select')) {
          const r = box.getBoundingClientRect(), s = sheet.getBoundingClientRect();
          const middle = r.y + r.height / 2;
          if (middle < s.top || middle > s.bottom) continue;
          if (over(r, dialog)) dialogs += 1;
          if (over(r, target)) buttons += 1;
          if (!veil.contains(top(box))) wrong.push(`${box.id} at ${y}`);
        }
      }
      return { dialogs, buttons, wrong };
    }""")
    assert behind["dialogs"], "no answer box was ever behind the dialog"
    # On a phone the button stands over the bottom bar, where no answer box goes.
    assert behind["buttons"] or name == "phone", "no answer box was ever behind the button"
    assert behind["wrong"] == []
    # The hardest place: a text box right behind the button, and a real mouse.
    button.evaluate("""(button) => {
      const middle = (el) => { const r = el.getBoundingClientRect(); return r.y + r.height / 2; };
      const sheet = document.querySelector('.exam-sheet');
      sheet.scrollTop += middle(document.querySelector('#exam-q3')) - middle(button);
    }""")
    place = button.bounding_box()
    assert place
    page.mouse.click(place["x"] + place["width"] / 2, place["y"] + place["height"] / 2)
    score(page, 0)


@pytest.mark.e2e
def test_a_refused_answer_does_not_stop_the_others(browser: Browser) -> None:
    page = room(browser, "refused")
    field(page, 2).fill(KEY[1])
    refuse(page, 3)  # in one request with question 2
    field(page, 4).fill("first")
    expect(status(page)).to_contain_text(UNSENT)
    expect(page.get_by_role("alert")).to_have_count(0)
    assert saved(page) == {2: KEY[1], 4: "first"}
    shot(page, "refused")
    field(page, 4).fill(KEY[3])  # and later ones
    page.wait_for_timeout(2500)
    expect(status(page)).to_contain_text(UNSENT)
    assert saved(page) == {2: KEY[1], 4: KEY[3]}
    # It is not sent again and again, and it is still here after a reload.
    puts: list[str] = []
    page.on("request", lambda r: puts.append(r.post_data or "") if r.method == "PUT" else None)
    page.wait_for_timeout(3000)
    assert not [p for p in puts if "bad" in p]
    page.reload()
    expect(status(page)).to_contain_text(UNSENT)
    field(page, 3).fill(KEY[2])  # typed again, it is sent
    expect(status(page)).to_contain_text(SAVED)
    assert saved(page) == {2: KEY[1], 3: KEY[2], 4: KEY[3]}


@pytest.mark.e2e
def test_submitting_warns_about_a_refused_answer_once_then_grades_the_rest(browser: Browser) -> None:
    page = room(browser, "submit")
    refuse(page, 3)
    field(page, 2).fill(KEY[1])
    field(page, 4).fill(KEY[3])
    page.get_by_role("button", name="Nộp bài").click()
    submit(page)
    warning = page.get_by_role("alertdialog").get_by_role("alert")
    expect(warning).to_contain_text("Còn 1 câu chưa gửi được")
    assert saved(page) == {2: KEY[1], 4: KEY[3]}
    shot(page, "submit-warning")
    submit(page)
    score(page, 2)


@pytest.mark.e2e
def test_submitting_warns_again_when_another_answer_is_refused(browser: Browser) -> None:
    page = room(browser, "again")
    refuse(page, 3)
    page.get_by_role("button", name="Nộp bài").click()
    submit(page)
    warning = page.get_by_role("alertdialog").get_by_role("alert")
    expect(warning).to_contain_text("Còn 1 câu chưa gửi được")
    page.get_by_role("alertdialog").get_by_role("button", name="Làm tiếp").click()
    field(page, 3).fill(KEY[2])
    expect(status(page)).to_contain_text(SAVED)
    refuse(page, 4)
    expect(status(page)).to_contain_text(UNSENT)
    page.get_by_role("button", name="Nộp bài").click()
    submit(page)
    expect(page.get_by_role("button", name="Đang nộp…")).to_have_count(0)
    expect(warning).to_contain_text("Còn 1 câu chưa gửi được")
    submit(page)
    score(page, 1)


@pytest.mark.e2e
def test_a_reload_drops_a_refused_answer_only_when_the_server_has_a_later_one(browser: Browser) -> None:
    old = room(browser, "back")
    field(old, 3).fill("first")
    expect(status(old)).to_contain_text(SAVED)
    refuse(old, 3)
    expect(status(old)).to_contain_text(UNSENT)
    old.reload()  # newer than the server's: kept
    expect(status(old)).to_contain_text(UNSENT)
    expect(field(old, 3)).to_have_value(re.compile("^bad"))
    new = room(browser, "back")
    field(new, 3).fill(KEY[2])
    expect(status(new)).to_contain_text(SAVED)
    old.reload()
    expect(field(old, 3)).to_have_value(KEY[2])
    field(old, 4).fill(KEY[3])
    expect(status(old)).to_contain_text(SAVED)
    assert saved(old) == {3: KEY[2], 4: KEY[3]}


@pytest.mark.e2e
def test_answers_stuck_by_the_old_page_are_sent_after_a_reload(browser: Browser) -> None:
    context = browser.new_context()
    page = room(browser, "stuck", context)
    # The rows the old page left behind when it stopped sending.
    page.evaluate(
        """async ([attemptId, values]) => {
          const db = await new Promise((ok) => {
            const r = indexedDB.open('panxg-exam', 1); r.onsuccess = () => ok(r.result);
          });
          const tx = db.transaction('answers', 'readwrite');
          values.forEach((value, i) => tx.objectStore('answers').put(
            { id: `${attemptId}:${i + 1}`, attemptId, number: i + 1, value, marked: false, seq: 1 }));
          await new Promise((ok) => { tx.oncomplete = ok; });
          db.close();
        }""",
        [re.search(r"[0-9a-f-]{36}", page.url).group(), RIGHT],  # type: ignore[union-attr]
    )
    assert saved(page) == {}
    page.reload()
    expect(status(page)).to_contain_text(SAVED)
    assert saved(page) == dict(enumerate(RIGHT, 1))


@pytest.mark.e2e
def test_when_time_runs_out_the_rest_is_sent_and_graded(browser: Browser) -> None:
    context = browser.new_context()

    def short(route: Any) -> None:
        """Only this page believes that a few seconds are left."""
        res = route.fetch()
        body = res.json()
        if body.get("status") == "in_progress":
            body["deadlineAt"] = (datetime.now(UTC) + timedelta(seconds=6)).isoformat()
        route.fulfill(response=res, json=body)

    context.route(re.compile(r"/api/attempts/[0-9a-f-]{36}$"), short)
    page = room(browser, "time", context)
    refuse(page, 2)
    for _ in range(100):  # typed until the last moment, so no pause lets the page save early
        if page.get_by_text("Hết giờ.").count():
            break
        if field(page, 3).is_enabled():
            field(page, 3).fill(KEY[2], force=True)
        page.wait_for_timeout(100)
    expect(page.get_by_text("Hết giờ.")).to_be_visible()
    page.wait_for_timeout(1500)
    assert saved(page) == {3: KEY[2]}
    page.request.post(f"{WEB_URL}/api/e2e/expire-attempts")
    score(page, 1)


@pytest.mark.e2e
def test_takeover_works_while_an_answer_is_refused(browser: Browser) -> None:
    old = room(browser, "two")
    refuse(old, 3)
    expect(status(old)).to_contain_text(UNSENT)
    new = room(browser, "two")
    field(new, 2).fill(KEY[1])
    expect(status(new)).to_contain_text(SAVED)
    # Nothing is left to send here but the refused answer: the page still learns that it lost the pen.
    expect(old.get_by_role("alert")).to_contain_text("thiết bị khác", timeout=20000)
    old.get_by_role("button", name="Làm tiếp trên máy này").click()
    expect(field(old, 2)).to_have_value(KEY[1])
    expect(status(old)).to_contain_text(UNSENT)
    field(old, 4).fill(KEY[3])
    field(old, 3).fill(KEY[2])
    expect(status(old)).to_contain_text(SAVED)
    assert saved(old) == {2: KEY[1], 3: KEY[2], 4: KEY[3]}
