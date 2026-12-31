"""The PO grades the explanations of one test in the file that `npa-ai-gate` writes. Invented content only."""

from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright
from test_explain_db import typed_test
from test_explain_review import explain

from conftest import Harness
from npa_api import cli

HTML = "<img src=x onerror=\"document.title='hacked'\"></script><script>document.title='hacked'</script>"
QUESTIONS = [
    {"number": 1, "questionType": "tfng", "prompt": f"Bees sleep. {HTML}", "options": []},
    {"number": 2, "questionType": "multiple_choice", "prompt": "Pick PROMPT-TWO", "options": ["wax", "mud"]},
    {"number": 3, "questionType": "short_answer", "prompt": "Name it", "options": [], "wordLimit": 2},
]
KEY = [
    {"number": 1, "answers": ["NOT GIVEN"]},
    {"number": 2, "answers": ["A"]},
    {"number": 3, "answers": ["wax"]},
]


def card(page: Page, number: int):  # type: ignore[no-untyped-def]
    return page.get_by_role("article", name=f"Câu {number}", exact=True)


PUT_BACK = "(kept) => Object.entries(JSON.parse(kept)).forEach((e) => localStorage.setItem(...e))"


def reload(page: Page) -> None:
    """Chrome keeps what a private window stores only in the memory of one process. If that process dies, all
    is gone at once (#323). It is put back one time: a page that lost its grades by itself loses them again."""
    kept = page.evaluate("JSON.stringify(localStorage)")
    page.reload()
    if kept != "{}" and page.evaluate("localStorage.length") == 0:
        page.evaluate(PUT_BACK, kept)
        page.reload()


def result(page: Page) -> str:
    return page.get_by_label("Kết quả để dán vào issue").input_value()


@pytest.mark.e2e
def test_a_test_as_large_as_the_pilot_gate_has_no_warning(
    h: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def made(email: str, count: int, tfng: int) -> str:
        """One T/F/NG question has the answer Not Given. The rest is Y/N/NG, all with that answer."""
        numbers = range(1, count + 1)
        kinds = {n: "tfng" if n <= tfng else "ynng" for n in numbers}
        questions = [
            {"number": n, "questionType": kinds[n], "prompt": "Bees.", "options": []} for n in numbers
        ]
        key = [{"number": n, "answers": ["TRUE" if 1 < n <= tfng else "NOT GIVEN"]} for n in numbers]
        return typed_test(h, email, questions, key)[1]

    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setattr(cli, "AI_GATE_DIR", tmp_path)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page()
            for email, count, tfng, warnings in [
                ("gate-40-4@test.local", 40, 4, []),
                ("gate-39-4@test.local", 39, 4, ["chỉ có 39 câu"]),
                ("gate-40-3@test.local", 40, 3, ["chỉ có 3 câu thuộc dạng True/False/Not Given"]),
            ]:
                tid = made(email, count, tfng)
                monkeypatch.setattr("sys.argv", ["npa-ai-gate", tid])
                cli.ai_gate_command()
                page.goto((tmp_path / f"{tid}.html").as_uri())
                expect(page.get_by_role("article")).to_have_count(count)
                expect(page.locator("#warnings li")).to_have_count(len(warnings))
                assert result(page).count("Cảnh báo") == len(warnings)
                for text in warnings:
                    expect(page.locator("#warnings")).to_contain_text(text)
                    assert text in result(page)
        finally:
            browser.close()


@pytest.mark.e2e
def test_the_po_grades_a_test_offline(h: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, tid, _ = typed_test(h, "gate-e2e@test.local", QUESTIONS, KEY, body="Bees build cells from wax.")
    explain(h, tid, 1, f"WHY-ONE {HTML}", {"true": "NO-TRUE"})
    explain(h, tid, 2, 'WHY-TWO "Bees build cells from wax".', {"b": "NO-MUD"})
    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setattr(cli, "AI_GATE_DIR", tmp_path)
    monkeypatch.setattr("sys.argv", ["npa-ai-gate", tid])
    with sync_playwright() as p:
        browser: Browser = p.chromium.launch(channel="chrome", headless=True)
        try:
            grade(browser, h, tid, (tmp_path / f"{tid}.html").as_uri())
        finally:
            browser.close()


def grade(browser: Browser, h: Harness, tid: str, url: str) -> None:
    context = browser.new_context(viewport={"width": 1280, "height": 800}, offline=True)
    page = context.new_page()
    requests: list[str] = []
    errors: list[str] = []
    page.on("request", lambda r: requests.append(r.url))
    page.on("pageerror", lambda e: errors.append(str(e)))
    verdict = page.locator("#verdict")

    # A question without an explanation is on the list and holds the result back.
    cli.ai_gate_command()
    page.goto(url)
    expect(page.get_by_role("article")).to_have_count(3)
    expect(card(page, 3)).to_contain_text("Chưa có. AI chưa viết")
    expect(card(page, 3).get_by_role("radio")).to_have_count(0)
    expect(card(page, 1)).to_contain_text(f"Bees sleep. {HTML}")
    expect(card(page, 1)).to_contain_text(f"WHY-ONE {HTML}")
    expect(card(page, 2)).to_contain_text('Có trong đề: "Bees build cells from wax"')
    card(page, 2).get_by_text("Mở bài đọc").click()
    expect(card(page, 2).get_by_text("Bees build cells from wax.", exact=True)).to_be_visible()
    expect(page.get_by_text("Đã chấm 0/3 câu")).to_be_visible()

    # By mouse and by keyboard, each grade in one step.
    card(page, 1).get_by_text("Đúng", exact=True).click()
    card(page, 2).get_by_role("radio", name="Đúng").focus()
    page.keyboard.press("Space")
    expect(page.get_by_text("Đã chấm 2/3 câu")).to_be_visible()
    expect(page.get_by_text("Câu mà đáp án đúng là Not Given: đã chấm 1/1")).to_be_visible()
    expect(verdict).to_have_text("Chưa đạt")
    expect(page.locator("#conditions")).to_have_text("Chưa có Lời giải thích (1 câu): 3")

    # The explanation arrives: the file is written again and the grades stay.
    explain(h, tid, 3, "WHY-THREE", {})
    cli.ai_gate_command()
    reload(page)
    expect(page.locator("#conditions")).to_have_text("Chưa chấm (1 câu): 3")
    card(page, 3).get_by_text("Sai nhẹ").click()
    expect(verdict).to_have_text("Đạt")
    reload(page)
    expect(verdict).to_have_text("Đạt")
    expect(card(page, 3).get_by_role("radio", name="Sai nhẹ")).to_be_checked()

    # The test is smaller than the pilot gate asks for: a warning, not a condition.
    expect(page.locator("#warnings")).to_contain_text("ít hơn 40 câu")
    expect(page.locator("#warnings")).to_contain_text("ít hơn 4 câu")

    # A level that the page never writes is no grade, whatever the hash.
    slot = f"npa-ai-gate:{tid}:3"
    saved = page.evaluate("(slot) => localStorage.getItem(slot)", slot)
    for level in ("bogus", 1, True, ["minor"], "toString", "constructor"):
        page.evaluate(
            """([slot, saved, level]) =>
                 localStorage.setItem(slot, JSON.stringify({ ...JSON.parse(saved), level }))""",
            [slot, saved, level],
        )
        reload(page)
        expect(verdict).to_have_text("Chưa đạt")
        expect(page.locator("#conditions")).to_have_text("Chưa chấm (1 câu): 3")
    page.evaluate("([slot, saved]) => localStorage.setItem(slot, saved)", [slot, saved])
    reload(page)
    expect(verdict).to_have_text("Đạt")

    # A second open tab follows the first, and the first follows it back.
    other = context.new_page()
    other.on("pageerror", lambda e: errors.append(str(e)))
    other.goto(url)
    expect(other.locator("#verdict")).to_have_text("Đạt")
    card(page, 2).get_by_text("Sai nghiêm trọng").click()
    expect(other.locator("#verdict")).to_have_text("Chưa đạt")
    expect(card(other, 2).get_by_role("radio", name="Sai nghiêm trọng")).to_be_checked()
    assert "Cổng AI: CHƯA ĐẠT" in result(other)
    card(other, 2).get_by_text("Đúng", exact=True).click()
    card(other, 1).get_by_role("checkbox").check()
    expect(page.locator("#conditions")).to_have_text("Mâu thuẫn với đáp án (1 câu): 1")
    expect(card(page, 1).get_by_role("checkbox")).to_be_checked()
    card(other, 1).get_by_role("checkbox").uncheck()
    expect(verdict).to_have_text("Đạt")
    kept = other.evaluate("JSON.stringify(localStorage)")
    other.evaluate("localStorage.clear()")
    expect(page.get_by_text("Đã chấm 0/3 câu")).to_be_visible()
    expect(page.locator("input:checked")).to_have_count(0)
    other.evaluate(PUT_BACK, kept)
    expect(verdict).to_have_text("Đạt")
    other.close()

    # The copied result: counts and question numbers. The test must not touch the real clipboard.
    page.evaluate(
        """addEventListener('copy', (e) => {
             const box = document.activeElement;
             window.copiedText = box.value.slice(box.selectionStart, box.selectionEnd);
             e.preventDefault();
           })"""
    )
    page.get_by_role("button", name="Chép kết quả").click()
    expect(page.get_by_text("Đã chép")).to_be_visible()
    assert (
        page.evaluate("window.copiedText")
        == result(page)
        == (
            f"Cổng AI: ĐẠT\nĐề: {tid}\n"
            "Cảnh báo: Đề chỉ có 3 câu, ít hơn 40 câu của cổng pilot\n"
            "Cảnh báo: Đề chỉ có 1 câu thuộc dạng True/False/Not Given, ít hơn 4 câu của cổng pilot\n"
            "Đã chấm 3/3 câu\nCâu mà đáp án đúng là Not Given: đã chấm 1/1\n"
            "Đúng: 2\nSai nhẹ: 1 (câu 3)\n"
            "Có trích dẫn không có trong đề: 0\nSai nghiêm trọng: 0\nMâu thuẫn với đáp án: 0\nChưa chấm: 0\n"
            "Chưa có Lời giải thích: 0"
        )
    )

    # One serious error or one contradiction is enough to fail.
    card(page, 2).get_by_text("Sai nghiêm trọng").click()
    expect(verdict).to_have_text("Chưa đạt")
    expect(page.locator("#conditions")).to_have_text("Sai nghiêm trọng (1 câu): 2")
    card(page, 2).get_by_text("Đúng", exact=True).click()
    expect(verdict).to_have_text("Đạt")
    card(page, 1).get_by_role("checkbox", name="Mâu thuẫn với đáp án").check()
    reload(page)
    expect(verdict).to_have_text("Chưa đạt")
    assert "Mâu thuẫn với đáp án: 1 (câu 1)" in result(page)
    card(page, 1).get_by_role("checkbox", name="Mâu thuẫn với đáp án").uncheck()

    # A changed explanation loses its grade, and a false quote fails whatever the grade.
    h.owner_rows(
        "update keys.question_explanations set correct = 'WHY-TWO \"bees never build any nest\"'"
        " where test_id = %s and correct like 'WHY-TWO%%'",
        (tid,),
    )
    cli.ai_gate_command()
    reload(page)
    expect(page.get_by_text("Đã chấm 2/3 câu")).to_be_visible()
    expect(card(page, 2).locator("input:checked")).to_have_count(0)
    card(page, 2).get_by_text("Đúng", exact=True).click()
    expect(page.locator("#conditions")).to_have_text("Có trích dẫn không có trong đề (1 câu): 2")
    expect(card(page, 2)).to_contain_text("KHÔNG có trong đề")

    assert page.title() == "Chấm cổng AI"
    assert errors == [] and set(requests) == {url}
    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth") <= width
