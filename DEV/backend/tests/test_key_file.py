"""#267: a teacher's PDF or Word file fills the draft key. All questions and answers here are invented."""

import io
import logging
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fakes import docx_line, docx_table, make_docx, make_key_pdf, make_pdf
from test_exam_keys import items_of, make, review
from test_key_import import post, stored

from conftest import Harness
from npa_api.authoring.application.ports import PdfRejected
from npa_api.authoring.domain.asset import DOCX_TYPE
from npa_api.authoring.domain.key_import import KeyLine, parse_key_lines
from npa_api.authoring.infrastructure import docx
from npa_api.authoring.infrastructure.key_lines import key_lines

PDF = "application/pdf"


@pytest.fixture(scope="module")
def t(h: Harness) -> dict[str, Any]:
    a = h.create_user("kf-a@test.local", "teacher")
    return {"a": h.login("kf-a@test.local"), "id": a}


def parse(*texts: str, page: int | None = 1) -> dict[int, tuple[list[str], bool]]:
    lines = [KeyLine(text, page, None, None) for text in texts]
    return {d.number: (d.answers, d.flagged) for d in parse_key_lines(lines)}


def read(tmp_path: Path, data: bytes) -> dict[int, tuple[list[str], bool]]:
    path = tmp_path / "key"
    path.write_bytes(data)
    return {d.number: (d.answers, d.flagged) for d in parse_key_lines(key_lines(path))}


def upload(h: Harness, t: dict[str, Any], tid: str, data: bytes, media: str = DOCX_TYPE) -> Any:
    h.client.cookies.clear()
    return h.client.put(
        f"/api/tests/{tid}/key-source?read=true",
        content=data,
        headers={"content-type": media, "cookie": t["a"]},
    )


def fill(h: Harness, t: dict[str, Any], tid: str, data: bytes, media: str = DOCX_TYPE) -> Any:
    res = upload(h, t, tid, data, media)
    assert res.status_code == 200, res.text
    done = post(h, t, tid, "import")
    assert done.status == 200
    return done.json


# ---- AC5: the layouts ----


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("1. TRUE", {1: "TRUE"}),
        ("1 TRUE", {1: "TRUE"}),
        ("1.TRUE", {1: "TRUE"}),
        ("1 – TRUE", {1: "TRUE"}),
        ("1 A 2 B 3 C", {1: "A", 2: "B", 3: "C"}),
        ("1.harbour 2.copper", {1: "harbour", 2: "copper"}),
        ("Q1: TRUE", {1: "TRUE"}),
        ("Q1: TRUE Q2: FALSE", {1: "TRUE", 2: "FALSE"}),
        ("Question 2: B", {2: "B"}),
        ("Câu 3: B", {3: "B"}),
    ],
)
def test_one_line_layouts(text: str, found: dict[int, str]) -> None:
    assert parse(text) == {n: ([a], False) for n, a in found.items()}


@pytest.mark.parametrize(
    "text",
    ["21-22. B, D", "21–22 B, D", "21 - 22. B; D", "21/22: B and D", "Questions 21-22: B, D", "21-22. B D"],
)
def test_one_answer_for_several_questions(text: str) -> None:
    [first, second] = parse_key_lines([KeyLine(text, 1, None, None)])
    assert (first.number, first.answers, first.place, first.flagged) == (21, ["B", "D"], 0, False)
    assert (second.number, second.answers, second.place, second.flagged) == (22, ["B", "D"], 1, False)


def test_a_range_between_other_answers() -> None:
    both = (["B", "D"], False)
    assert parse("20. A 21-22. B, D 23. C") == {20: (["A"], False), 21: both, 22: both, 23: (["C"], False)}


def test_a_range_with_another_number_of_letters_is_not_guessed() -> None:
    assert parse("21-22. B") == {21: ([], True), 22: ([], True)}


@pytest.mark.parametrize("text", ["Questions 1-5: choose TRUE or FALSE", "Questions 1-13", "1 2 3 4", "12"])
def test_headings_and_rows_of_numbers_are_no_answers(text: str) -> None:
    assert parse(text) == {}


def test_what_can_be_read_in_two_ways_is_flagged() -> None:
    # "1 2": question 1 with answer 2, or the numbers of two columns.
    assert parse("1 2") == {1: (["2"], True)}
    # Is 30 a question or part of the answer?
    assert parse("5. about 30 minutes") == {5: (["about 30 minutes"], True)}
    assert parse("5 harbour Q7 copper") == {5: (["harbour Q7 copper"], True)}


def test_number_and_answer_on_lines_of_their_own() -> None:
    found = parse("Question", "Answer", "1", "TRUE", "2", "30 minutes", "Q3", "15", "4.", "B")
    assert found == {1: (["TRUE"], False), 2: (["30 minutes"], False), 3: (["15"], False), 4: (["B"], False)}


def test_cells_that_may_belong_elsewhere_are_flagged() -> None:
    # A third column or a second line of the answer.
    found = parse("1", "clay roof", "tiles", "2", "B")
    assert found == {1: (["clay roof"], True), 2: (["B"], False)}
    # Column by column: only the last number touches an answer.
    assert parse("1", "2", "3", "TRUE", "FALSE", "B") == {3: (["TRUE"], True)}
    # A page number is not a cell.
    assert parse("12", "Answer key") == {12: (["Answer key"], True)}


def test_a_cell_never_continues_on_the_next_page() -> None:
    lines = [KeyLine("1", 1, None, None), KeyLine("TRUE", 2, None, None)]
    assert parse_key_lines(lines) == []


ROWS = [("Câu", "Đáp án"), ("1", "TRUE"), ("2", "copper; copper wire"), ("Q3", "B"), ("21-22", "B, D")]
FOUND = {
    1: (["TRUE"], False),
    2: (["copper", "copper wire"], False),
    3: (["B"], False),
    21: (["B", "D"], False),
    22: (["B", "D"], False),
}


def test_table_in_word(tmp_path: Path) -> None:
    assert read(tmp_path, make_docx("Answer key", docx_table(*ROWS))) == FOUND


@pytest.mark.parametrize("gap", [50, 90])
def test_table_in_pdf(tmp_path: Path, gap: int) -> None:
    rows = [[(20, number), (20 + gap, answer)] for number, answer in [("No", "Answer"), *ROWS[1:]]]
    assert read(tmp_path, make_key_pdf(*rows)) == FOUND


def test_word_table_shapes(tmp_path: Path) -> None:
    two_sides = docx_table(("1", "TRUE", "11", "B"), ("2", "15", "12", ""))
    assert read(tmp_path, make_docx(two_sides)) == {
        1: (["TRUE"], False), 2: (["15"], False), 11: (["B"], False), 12: ([], True),
    }  # fmt: skip
    across = docx_table(("Câu", "1", "2", "3"), ("Đáp án", "A", "NOT GIVEN", "iv"))
    assert read(tmp_path, make_docx(across)) == {
        1: (["A"], False), 2: (["NOT GIVEN"], False), 3: (["iv"], False),
    }  # fmt: skip
    # Which of the two columns is the answer?
    assert read(tmp_path, make_docx(docx_table(("1", "copper", "line 4")))) == {1: (["copper"], True)}


@pytest.mark.parametrize("text", ["1. TRUE", "1 TRUE", "Q1: TRUE"])
def test_lines_in_word_and_pdf(tmp_path: Path, text: str) -> None:
    assert read(tmp_path, make_docx(text)) == {1: (["TRUE"], False)}
    assert read(tmp_path, make_pdf(text=text)) == {1: (["TRUE"], False)}


NUMBERING = b"""<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/>
<w:lvlText w:val="%1."/></w:lvl><w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="lowerLetter"/>
<w:lvlText w:val="%2."/></w:lvl></w:abstractNum>
<w:num w:numId="5"><w:abstractNumId w:val="0"/></w:num>
<w:num w:numId="6"><w:abstractNumId w:val="0"/><w:lvlOverride w:ilvl="0"><w:startOverride w:val="14"/>
</w:lvlOverride></w:num></w:numbering>"""


def test_numbers_word_writes_itself(tmp_path: Path) -> None:
    """Word turns a typed "1. TRUE" into a list, and the number is then not in the text."""

    def item(text: str, num: int, level: int = 0) -> str:
        return docx_line(text, f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="{num}"/></w:numPr>')

    body = [item("TRUE", 5), item("why", 5, 1), item("FALSE", 5), item("iv", 6), item("v", 6), item("B", 5)]
    found = read(tmp_path, make_docx(*body, extra={"word/numbering.xml": NUMBERING}))
    assert {n: a for n, (a, _) in found.items()} == {
        1: ["TRUE"],
        2: ["FALSE"],
        14: ["iv"],
        15: ["v"],
        16: ["B"],
    }


def test_word_text_is_read_as_shown(tmp_path: Path) -> None:
    split = "<w:p><w:r><w:t>1. cop</w:t></w:r><w:r><w:t>per</w:t><w:br/><w:t>2. B</w:t></w:r></w:p>"
    gone = "<w:p><w:r><w:t>3. A</w:t></w:r><w:del><w:r><w:delText> or C</w:delText></w:r></w:del></w:p>"
    stops = '<w:pPr><w:tabs><w:tab w:val="left"/></w:tabs></w:pPr>'
    tabs = f"<w:p>{stops}<w:r><w:t>4.</w:t><w:tab/><w:t>D</w:t></w:r></w:p>"
    found = read(tmp_path, make_docx(split, gone, tabs))
    assert {n: a for n, (a, _) in found.items()} == {1: ["copper"], 2: ["B"], 3: ["A"], 4: ["D"]}


# ---- AC8: a Word file is untrusted ----


def zipped(name: str, data: bytes, method: int = zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as z:
        z.writestr(name, data)
    return out.getvalue()


ENTITY = '<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
LAUGHS = '<!DOCTYPE d [<!ENTITY a "ha"><!ENTITY b "&a;&a;&a;">]>'
BROKEN = {
    "not a zip": b"PK\x03\x04 but not really",
    "cut": make_docx("1. TRUE")[:-40],
    "empty": b"",
    "another kind": zipped("xl/workbook.xml", b"<x/>"),
    "bad xml": zipped("word/document.xml", b"<w:document>"),
    "external entity": make_docx("1. &x;", prolog=ENTITY),
    "entities": make_docx("1. &b;", prolog=LAUGHS),
    "entity in the numbering": make_docx("1. A", extra={"word/numbering.xml": f"{ENTITY}<d/>".encode()}),
    "nested": make_docx("<w:p>" * 5000 + "</w:p>" * 5000),
    "lzma": zipped("word/document.xml", b"<w/>", zipfile.ZIP_LZMA),
}


@pytest.mark.parametrize("name", BROKEN)
def test_a_bad_word_file_is_refused_and_changes_nothing(h: Harness, t: dict[str, Any], name: str) -> None:
    tid = make(h, t)
    fill(h, t, tid, make_docx("1. TRUE"))
    before, files = stored(h, tid), dict(h.store.objects)
    res = upload(h, t, tid, BROKEN[name])
    assert (res.status_code, res.json()) == (422, {"error": "corrupt_docx"})
    assert (stored(h, tid), h.store.objects) == (before, files)
    assert h.client.get("/api/health").status_code == 200


@pytest.mark.parametrize("part", ["word/document.xml", "word/numbering.xml"])
def test_a_word_file_that_unpacks_too_large_is_refused(h: Harness, t: dict[str, Any], part: str) -> None:
    bomb = b"<a>" + b" " * (200 * 1024 * 1024)
    data = zipped(part, bomb) if "document" in part else make_docx("1. A", extra={part: bomb})
    assert len(data) < 1024 * 1024
    del bomb
    started = time.monotonic()
    res = upload(h, t, make(h, t), data)
    assert (res.status_code, res.json()) == (422, {"error": "docx_too_large"})
    assert time.monotonic() - started < 5


def test_a_false_size_in_the_zip_does_not_help(tmp_path: Path) -> None:
    data = zipped("word/document.xml", b"<a>" + b" " * (docx.MAX_XML + 1))
    size = (docx.MAX_XML + 4).to_bytes(4, "little")
    assert data.count(size) >= 1
    path = tmp_path / "key"
    path.write_bytes(data.replace(size, (10).to_bytes(4, "little")))
    with pytest.raises(PdfRejected):
        key_lines(path)


def test_a_large_word_file_is_refused_before_it_is_opened(h: Harness, t: dict[str, Any]) -> None:
    data = make_docx("1. A", extra={"word/media/p.png": b"x"}) + b"\0" * docx.MAX_FILE
    res = upload(h, t, make(h, t), data)
    assert (res.status_code, res.json()) == (422, {"error": "docx_too_large"})


def test_a_long_line_does_not_hold_the_server() -> None:
    started = time.monotonic()
    parse("1. " + "\t" * 500_000 + "x", "1 " * 300_000, "1-" * 300_000, "Q" * 300_000)
    assert time.monotonic() - started < 3


def test_a_word_file_is_only_a_key(h: Harness, t: dict[str, Any]) -> None:
    tid = make(h, t)
    for media, error in ((DOCX_TYPE, 415), (PDF, 422)):
        res = h.client.put(
            f"/api/tests/{tid}/pdf",
            content=make_docx("1. A"),
            headers={"content-type": media, "cookie": t["a"]},
        )
        assert (res.status_code, res.json()) == (error, {"error": "not_pdf"})


# ---- AC1 to AC4, AC6, AC7, AC10: the import ----


@pytest.mark.parametrize(
    ("data", "media", "page"),
    [(make_docx("1. TRUE", "2. FALSE"), DOCX_TYPE, None), (make_pdf(text="1. TRUE 2. FALSE"), PDF, 1)],
)
def test_a_file_fills_answers_that_wait_for_review(
    h: Harness, t: dict[str, Any], data: bytes, media: str, page: int | None
) -> None:
    tid = make(h, t)
    found = fill(h, t, tid, data, media)
    assert (found["filled"], found["notes"], found["unmatchedNumbers"]) == (2, [], [])
    items = items_of(h, t, tid)
    assert [(items[n]["answers"], items[n]["reviewed"], items[n]["flagged"]) for n in (1, 2)] == [
        (["TRUE"], False, False),
        (["FALSE"], False, False),
    ]
    assert items[1]["sourcePage"] == page
    assert h.owner_rows("select 1 from ocr_jobs") == []


def shape(
    h: Harness, tid: str, number: int, kind: str, limit: int | None = None, group: int | None = None
) -> None:
    h.owner_rows(
        """update questions set question_type = %s, word_limit = %s, answer_group = %s
           where test_id = %s and number = %s""",
        (kind, limit, group, tid, number),
    )


def test_every_doubt_is_named(h: Harness, t: dict[str, Any]) -> None:
    tid = make(h, t)
    for number, kind, limit in ((1, "tfng", None), (2, "note_completion", 2), (3, "short_answer", None)):
        shape(h, tid, number, kind, limit)
    items = [{"number": 4, "answers": ["harbour"]}, {"number": 5, "answers": ["B"]}]
    assert h.call(t["a"], "PUT", f"/api/tests/{tid}/key/items", {"items": items}).status == 200
    review(h, t, tid, [5])
    lines = ["1. YES", "2. clay roof tiles", "3. about 30 minutes", "4. port", "5. D", "98. A", "99. B"]
    found = fill(h, t, tid, make_docx(*lines))
    assert found["notes"] == [
        {"number": 1, "reason": "unfit", "file": ["YES"]},
        {"number": 2, "reason": "too_long", "file": ["clay roof tiles"]},
        {"number": 3, "reason": "unsure", "file": ["about 30 minutes"]},
        {"number": 4, "reason": "kept", "file": ["port"]},
        {"number": 5, "reason": "conflict", "file": ["D"]},
    ]
    assert found["unmatchedNumbers"] == [98, 99]
    rows = stored(h, tid)
    assert {n: (r["answers"], r["flagged"]) for n, r in rows.items()} == {
        1: (["YES"], True),
        2: (["clay roof tiles"], True),
        3: (["about 30 minutes"], True),
        4: (["harbour"], False),
        5: (["B"], True),
    }


def test_two_letters_of_a_group_and_of_two_questions(h: Harness, t: dict[str, Any]) -> None:
    tid = make(h, t)
    for number in (1, 2):
        shape(h, tid, number, "multiple_choice", None, 1)
    fill(h, t, tid, make_docx("1-2. B, D"))
    rows = stored(h, tid)
    assert [(rows[n]["answers"], rows[n]["flagged"]) for n in (1, 2)] == [(["B", "D"], False)] * 2
    for number in (1, 2):
        shape(h, tid, number, "multiple_choice")
    fill(h, t, tid, make_docx("1-2. B, D"))
    rows = stored(h, tid)
    assert [(rows[n]["answers"], rows[n]["flagged"]) for n in (1, 2)] == [(["B"], True), (["D"], True)]


def test_an_answer_still_being_saved_is_left_alone(h: Harness, t: dict[str, Any]) -> None:
    """The page names the questions whose typed answer the server may not have yet."""
    tid = make(h, t)
    assert upload(h, t, tid, make_docx("1. TRUE", "2. FALSE")).status_code == 200
    ids = {
        r["number"]: str(r["id"])
        for r in h.owner_rows("select id, number from questions where test_id = %s", (tid,))
    }
    res = h.call(t["a"], "POST", f"/api/tests/{tid}/key/import", {"keep": [ids[1]]})
    assert (res.status, res.json["filled"], res.json["kept"]) == (200, 1, 1)
    assert set(stored(h, tid)) == {2}


@pytest.mark.parametrize(
    ("data", "media", "error"),
    [
        (make_pdf(text=None), PDF, (409, "key_no_text_layer")),
        (make_pdf(text="Zorbs swim."), PDF, (422, "key_no_answers")),
        (make_docx("Zorbs swim."), DOCX_TYPE, (422, "key_no_answers")),
        (make_docx(), DOCX_TYPE, (422, "key_no_answers")),
        (b"\xd0\xcf\x11\xe0 old word", "application/msword", (415, "not_pdf")),
    ],
)
def test_a_file_without_answers_changes_nothing(
    h: Harness, t: dict[str, Any], data: bytes, media: str, error: tuple[int, str]
) -> None:
    tid = make(h, t)
    fill(h, t, tid, make_docx("1. TRUE"))
    before, files = stored(h, tid), dict(h.store.objects)
    res = upload(h, t, tid, data, media)
    assert (res.status_code, res.json()["error"]) == error
    assert (stored(h, tid), h.store.objects) == (before, files)
    assert h.owner_rows("select 1 from ocr_jobs") == []


def test_another_file_replaces_only_what_the_first_one_filled(h: Harness, t: dict[str, Any]) -> None:
    tid = make(h, t)
    fill(h, t, tid, make_docx("1. TRUE", "2. TRUE", "3. TRUE"))
    review(h, t, tid, [2])
    fill(h, t, tid, make_pdf(text="1. FALSE 2. FALSE 3. FALSE"), PDF)
    rows = stored(h, tid)
    assert {n: (r["answers"], r["reviewed_at"] is not None) for n, r in rows.items()} == {
        1: (["FALSE"], False),
        2: (["TRUE"], True),
        3: (["FALSE"], False),
    }
    assert len(h.store.objects) >= 1


# ---- AC9 ----


def test_the_file_is_in_no_log_and_closed_to_students(
    h: Harness, t: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    tid = make(h, t)
    with caplog.at_level(logging.DEBUG):
        fill(h, t, tid, make_docx("1. zebrafish"))
        upload(h, t, tid, make_docx("1. zebrafish &x;", prolog=ENTITY))
    assert "zebrafish" not in caplog.text
    audit = h.owner_rows("select * from audit_log where entity_id = %s", (tid,))
    assert audit and "zebrafish" not in str(audit)
    h.create_user("kf-student@test.local", "student", t["id"])
    student = h.login("kf-student@test.local")
    for method, path in (("GET", "key-source-url"), ("GET", "key"), ("POST", "key/import")):
        assert h.call(student, method, f"/api/tests/{tid}/{path}").status == 403
