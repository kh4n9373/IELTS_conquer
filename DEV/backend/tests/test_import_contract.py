"""What importing questions from JSON promises: the public format, which error wins, rows, audit and one
transaction."""

import hashlib
import json
from typing import Any
from uuid import uuid4

import pytest
import test_authoring_contract as authoring
from fastapi.testclient import TestClient
from test_assignment_contract import answer, error, while_locked
from test_authoring_contract import (
    CHOICE,
    TFNG,
    WORDS,
    Json,
    audit,
    broken,
    get,
    items,
    key,
    make,
    ready,
    save,
    second_version,
)

from conftest import Harness, Result

TABLES = authoring.TABLES


@pytest.fixture(scope="module")
def me(h: Harness) -> authoring.Teacher:
    teacher = h.create_user("ic-a@test.local", "teacher")
    h.create_user("ic-b@test.local", "teacher")
    cookie = h.login("ic-a@test.local")
    # A longer test of the same teacher: nothing below may read or change it.
    other = make(h, cookie)
    numbers = [{"number": n, "prompt": "?", "answers": ["TRUE"]} | TFNG for n in range(1, 96)]
    assert save(h, cookie, other, numbers).status == 200
    return authoring.Teacher(teacher, cookie, h.login("ic-b@test.local"), other)


def option(letter: str, text: str) -> Json:
    return {"key": letter, "text": text}


def group(kind: str = "tfng", answers: tuple[list[str], ...] = (["true"],), **extra: Any) -> Json:
    """One group; its questions are numbered by `doc`."""
    questions = [{"prompt": f"Prompt {i}", "answers": a} for i, a in enumerate(answers)]
    return {"type": kind, "instructions": "Do it", "questions": questions} | extra


def doc(*groups: Json, sections: int = 1, **extra: Any) -> Json:
    """The same groups in every section, numbered from 1."""
    out: list[Json] = []
    number = 0
    for i in range(sections):
        copies = json.loads(json.dumps(groups))
        for g in copies:
            for q in g["questions"]:
                number += 1
                q.setdefault("number", number)
        passage = {"title": f"Text {i}", "paragraphs": [{"label": "A", "text": "One"}, {"text": "Two"}]}
        out.append({"title": f"Part {i}", "passage": passage, "groups": copies})
    test = {"title": "T", "test_type": "course", "duration_minutes": 20, "source_type": "other"}
    return {"schema": "panxg-exam/v1", "skill": "reading", "test": test, "sections": out} | extra


def many(count: int) -> Json:
    """A document of `count` questions."""
    groups = [group(answers=(["TRUE"],) * min(40, count - start)) for start in range(0, count, 40)]
    return doc(*groups)


def send(h: Harness, cookie: str, tid: str, data: Any) -> Result:
    text = data if isinstance(data, str) else json.dumps(data)
    return h.call(cookie, "POST", f"/api/tests/{tid}/import", {"json": text})


def validate(h: Harness, me: authoring.Teacher, data: Any) -> Any:
    text = data if isinstance(data, str) else json.dumps(data)
    res = h.call(me.cookie, "POST", "/api/tests/import/validate", {"json": text})
    assert res.status == 200
    return res.json


def everything(h: Harness) -> list[list[Json]]:
    return [h.owner_rows(f"select * from {t} order by 1, 2, 3") for t in TABLES]


# ---- the public format ----


@pytest.mark.parametrize(
    ("path", "media", "sha"),
    [
        ("schema.json", "application/json",
         "a13cc12355fcfa4eaab526be3b150c52577a02818cde8b349a2807650c1f20ee"),
        ("ai-guide.md", "text/markdown; charset=utf-8",
         "b8790abbe017d61d663ade31dd049e50e0835929cd05f96a18e3d781b4538e4f"),
    ],
)  # fmt: skip
def test_the_public_format_is_the_same_to_the_byte(
    h: Harness, me: authoring.Teacher, path: str, media: str, sha: str
) -> None:
    """Teachers paste these into their AI tools. Change a hash only when the format is meant to change."""
    h.client.cookies.clear()
    res = h.client.get(f"/api/exam-schema/v1/{path}", headers={"cookie": me.cookie})
    assert (res.status_code, res.headers["content-type"]) == (200, media)
    assert hashlib.sha256(res.content).hexdigest() == sha


def test_a_valid_document_is_summed_up(h: Harness, me: authoring.Teacher) -> None:
    unsure = group("short_answer", (["moss"], ["fern"]), word_limit=1)
    unsure["questions"][0] |= {"uncertain": True, "uncertain_reason": "smudged"}
    unsure["questions"][1] |= {"uncertain": True}
    report = validate(h, me, doc(group(), unsure, sections=2, ai_notes=["Page 3 is missing"]))
    path = "sections.{}.groups.1.questions.{}.answers"
    default = "AI không chắc đáp án."

    def warning(code: str, where: str, number: int | None, message: str) -> Json:
        return {"code": code, "path": where, "number": number, "message": message}

    assert report == {
        "ok": True,
        "errors": [],
        "warnings": [
            warning("uncertain_answer", path.format(0, 0), 2, "smudged"),
            warning("uncertain_answer", path.format(0, 1), 3, default),
            warning("uncertain_answer", path.format(1, 0), 5, "smudged"),
            warning("uncertain_answer", path.format(1, 1), 6, default),
            warning("ai_note", "ai_notes.0", None, "Page 3 is missing"),
        ],
        "summary": {
            "title": "T",
            "testType": "course",
            "sections": 2,
            "questions": 6,
            "byType": {"tfng": 2, "short_answer": 4},
            "uncertain": 4,
        },
    }
    assert list(report) == ["ok", "errors", "warnings", "summary"]
    assert list(report["summary"]) == ["title", "testType", "sections", "questions", "byType", "uncertain"]
    assert list(report["warnings"][0]) == ["code", "path", "number", "message"]


AB = [option("A", "red"), option("B", "blue")]
ABC = [*AB, option("C", "green")]


@pytest.mark.parametrize(
    ("data", "found"),
    [
        ("{", [("invalid_json", "")]),
        ("é" * 500_001, [("too_large", "")]),
        ({}, [("invalid_field", p) for p in ("schema", "skill", "test", "sections")]),
        (doc(group(), extra=1), [("unknown_field", "extra")]),
        (doc(group(instructions=" ")), [("invalid_field", "sections.0.groups.0.instructions")]),
        (doc(group("multiple_choice_multi")), [("unsupported_type", "sections.0.groups.0.type")]),
        (doc(group("diagram_label")), [("unsupported_type", "sections.0.groups.0.type")]),
        (doc(group("essay")), [("unknown_type", "sections.0.groups.0.type")]),
        (doc(group("matching_features", (["A"],))), [("missing_options", "sections.0.groups.0.options")]),
        (
            doc(group("matching_features", (["A"],), options=[*AB, option("A", "x")])),
            [("duplicate_option", "sections.0.groups.0.options")],
        ),
        (doc(group(word_limit=2)), [("invalid_word_limit", "sections.0.groups.0.word_limit")]),
        (
            doc(group(select_count=2)),
            [("invalid_select_count", "sections.0.groups.0.select_count"),
             ("missing_prompt", "sections.0.groups.0.prompt")],
        ),
        (
            doc(group("multiple_choice", (["A"],), select_count=2, options=ABC, prompt="Two")),
            [("invalid_select_count", "sections.0.groups.0")],
        ),
        (doc(group("multiple_choice", (["A"],))), [("missing_options", "sections.0.groups.0.questions.0")]),
        (
            doc(group() | {"questions": [{"prompt": "?", "answers": ["TRUE"], "options": AB}]}),
            [("invalid_field", "sections.0.groups.0.questions.0.options")],
        ),
        (doc(group(content="{{1}} {{2}}")), [("bad_placeholder", "sections.0.groups.0.content")]),
        (doc(group("ynng", (["TRUE"],))), [("invalid_answer", "sections.0.groups.0.questions.0.answers")]),
        (doc(group(answers=([" "],))), [("invalid_answer", "sections.0.groups.0.questions.0.answers")]),
        (doc(group(answers=(["x" * 101],))), [("invalid_answer", "sections.0.groups.0.questions.0.answers")]),
        (
            doc(group("short_answer", (["x" * 101],))),
            [("invalid_answer", "sections.0.groups.0.questions.0.answers")],
        ),
        (
            doc(group("matching_features", (["C"],), options=AB)),
            [("answer_not_option", "sections.0.groups.0.questions.0.answers")],
        ),
        (
            doc(group("multiple_choice", (["A", "B"], ["C"]), select_count=2, options=ABC, prompt="Two")),
            [("invalid_answer", "sections.0.groups.0.questions.0.answers")],
        ),
        (
            doc(group("multiple_choice", (["A"], ["a"]), select_count=2, options=ABC, prompt="Two")),
            [("duplicate_answer", "sections.0.groups.0")],
        ),
        (
            doc(group("short_answer", (["two words"],), word_limit=1)),
            [("answer_too_long", "sections.0.groups.0.questions.0.answers")],
        ),
        (
            doc(group() | {"questions": [{"number": 1, "prompt": "?", "answers": ["TRUE"]}] * 2}),
            [("duplicate_number", "sections")],
        ),
        (
            doc(group() | {"questions": [{"number": 2, "prompt": "?", "answers": ["TRUE"]}]}),
            [("number_gap", "sections")],
        ),
    ],
)  # fmt: skip
def test_a_broken_document_is_reported_and_refused(
    h: Harness, me: authoring.Teacher, data: Any, found: list[tuple[str, str]]
) -> None:
    report = validate(h, me, data)
    assert [(e["code"], e["path"]) for e in report["errors"]] == found
    assert (report["ok"], report["summary"]) == (False, None)
    assert answer(send(h, me.cookie, make(h, me.cookie), data)) == error(400, "import_invalid")


def test_a_passage_may_have_30000_characters(h: Harness, me: authoring.Teacher) -> None:
    data = doc(group())
    data["sections"][0]["passage"] = {"paragraphs": [{"text": "x" * 10_000}] * 3}
    assert validate(h, me, data)["ok"]
    data["sections"][0]["passage"]["paragraphs"].append({"text": "x"})
    [found] = validate(h, me, data)["errors"]
    assert (found["code"], found["path"]) == ("too_large", "sections.0.passage")


def test_warnings_do_not_refuse_a_document(h: Harness, me: authoring.Teacher) -> None:
    data = doc(group() | {"questions": [{"answers": ["TRUE"]}]})
    data["test"]["test_type"] = "ielts_standard"
    report = validate(h, me, data)
    assert [(w["code"], w["path"], w["number"]) for w in report["warnings"]] == [
        ("missing_prompt", "sections.0.groups.0.questions.0", 1),
        ("ielts_shape", "test", None),
    ]
    assert report["ok"]


# ---- what is stored ----


def questions(h: Harness, me: authoring.Teacher, tid: str) -> list[Json]:
    return [q for s in get(h, me, tid)["sections"] for q in s["questions"]]


def test_every_field_is_stored(h: Harness, me: authoring.Teacher) -> None:
    tid = make(h, me.cookie)
    first = [CHOICE | {"answers": ["B"]}, WORDS | {"answers": ["moss"]}]
    assert save(h, me.cookie, tid, first).status == 200
    [kept] = get(h, me, tid)["sections"]
    before, neighbour = items(h, tid), everything(h)
    pair = group("multiple_choice", (["c"], ["A"]), select_count=2, options=ABC, prompt="Choose two")
    single = group("multiple_choice", (["b"],))
    single["questions"][0]["options"] = [option("A", "x" * 301), option("b", "blue")]
    blanks = group("note_completion", (["four", "4"], ["sun"]), word_limit=2, content="a {{4}}\n| b {{5}} |")
    for q in blanks["questions"]:
        del q["prompt"]
    blanks["questions"][1] |= {"uncertain": True, "uncertain_reason": "smudged"}
    match = group("matching_features", (["II"],), options=[option("i", "one"), option("ii", "two")])
    long = group(answers=([" true "],))
    long["questions"][0] |= {"prompt": "y" * 2000, "uncertain": True}
    data = doc(pair, single, blanks, match, long)
    data["sections"][0] |= {
        "suggested_minutes": 15,
        "units_primary": ["Unit 1"],
        "units_secondary": ["Unit 2", "Unit 3"],
    }
    data["sections"].append(json.loads(json.dumps(doc(group())["sections"][0])))
    data["sections"][1]["groups"][0]["questions"][0]["number"] = 8
    del data["sections"][1]["passage"]["title"]

    res = send(h, me.cookie, tid, data)
    assert res.status == 200
    full = get(h, me, tid)
    del full["ocr"]
    assert (res.json, list(res.json)) == (full, list(full))
    old, one, two = full["sections"]
    assert old == kept
    plain = ("position", "title", "body", "suggestedMinutes", "passagePages", "questionPages",
             "unitsPrimary", "unitsSecondary")  # fmt: skip
    assert [one[k] for k in plain] == [
        2, "Part 0", "Text 0\n\nA  One\n\nTwo", 15, [], [], ["Unit 1"], ["Unit 2", "Unit 3"],
    ]  # fmt: skip
    assert [two[k] for k in plain] == [3, "Part 0", "A  One\n\nTwo", None, [], [], [], []]

    def question(
        number: int, kind: str, prompt: str, options: list[str], limit: Any = None, lead: Any = None
    ) -> Json:
        return {
            "number": number,
            "questionType": kind,
            "wordLimit": limit,
            "answerGroup": lead,
            "prompt": prompt,
            "options": options,
        }

    colours = ["red", "blue", "green"]
    imported = [q for s in (one, two) for q in s["questions"]]
    assert len({q.pop("id") for q in imported}) == len(imported)
    assert imported == [
        question(3, "multiple_choice", "Do it\n\nChoose two\n\nPrompt 0", colours, lead=3),
        question(4, "multiple_choice", "Prompt 1", colours, lead=3),
        question(5, "multiple_choice", "Do it\n\nPrompt 0", ["x" * 299 + "…", "blue"]),
        question(6, "note_completion", "Do it\n\na (6) ________\n| b (7) ________ |", [], 2),
        question(7, "note_completion", "b (7) ________", [], 2),
        question(8, "matching_features", "Do it\n\ni  one\nii  two\n\nPrompt 0", ["i", "ii"]),
        question(9, "tfng", "Do it\n\n" + "y" * 1992 + "…", []),
        question(10, "tfng", "Do it\n\nPrompt 0", []),
    ]
    stored = items(h, tid)
    assert {n: stored[n] for n in before} == before
    assert {n: (i["answers"], i["flagged"], i["note"]) for n, i in stored.items() if n > 2} == {
        3: (["C"], False, None),
        4: (["A"], False, None),
        5: (["B"], False, None),
        6: (["four", "4"], False, None),
        7: (["sun"], True, "smudged"),
        8: (["ii"], False, None),
        9: (["TRUE"], True, "AI không chắc đáp án."),
        10: (["TRUE"], False, None),
    }
    for number in range(3, 11):
        item = stored[number]
        assert (item["origin"], item["teacher_id"]) == ("import", me.id)
        assert {item[k] for k in ("reviewed_at", "reviewed_by", "source_page", "source_bbox")} == {None}
    assert [action for action, *_ in audit(h, tid)] == ["test.create", "test.structure", "test.import"]
    assert audit(h, tid)[-1] == ("test.import", None, {"sections": 2, "questions": 8, "uncertain": 2})
    # Only rows of this test were added; nothing else changed.
    for was, now in zip(neighbour, everything(h), strict=True):
        assert [row for row in was if row not in now] == []


def test_questions_without_a_prompt_of_their_own(h: Harness, me: authoring.Teacher) -> None:
    blanks = group("short_answer", (["a b c"], ["d"]), content="only {{1}}")
    shared = group(answers=(["TRUE"], ["FALSE"], ["TRUE"]), prompt="Is it true?")
    bare = group(answers=(["TRUE"], ["FALSE"]))
    for g in (blanks, shared, bare):
        for q in g["questions"]:
            del q["prompt"]
    tid = make(h, me.cookie)
    assert send(h, me.cookie, tid, doc(blanks, shared, bare)).status == 200
    assert [q["prompt"] for q in questions(h, me, tid)] == [
        "Do it\n\nonly (1) ________",
        "",
        "Do it\n\nIs it true?",
        "Is it true?",
        "Is it true?",
        "Do it",
        "",
    ]


def test_the_first_import_starts_the_key(h: Harness, me: authoring.Teacher) -> None:
    tid = make(h, me.cookie)
    assert send(h, me.cookie, tid, doc(group())).status == 200
    versions = h.owner_rows(
        "select version, teacher_id, approved_at from keys.answer_key_versions where test_id = %s", (tid,)
    )
    assert versions == [{"version": 1, "teacher_id": me.id, "approved_at": None}]
    [section] = get(h, me, tid)["sections"]
    assert (section["position"], [q["number"] for q in section["questions"]]) == (1, [1])


def test_answers_of_deleted_questions_do_not_land_on_the_new_ones(h: Harness, me: authoring.Teacher) -> None:
    tid = ready(h, me)
    second_version(h, tid)
    h.owner_rows(
        """insert into keys.answer_key_items (version_id, teacher_id, question_number, answers, origin)
           select id, teacher_id, n, '{left}', 'manual' from keys.answer_key_versions,
             generate_series(3, 9) n where test_id = %s""",
        (tid,),
    )
    # 1 has no question any more, but only numbers above the last one are cleared.
    h.owner_rows("delete from questions where test_id = %s and number = 1", (tid,))
    old, draft, neighbour = items(h, tid, 1), items(h, tid, 2), items(h, me.other_test)
    assert send(h, me.cookie, tid, doc(group(answers=(["TRUE"], ["FALSE"])))).status == 200
    now = items(h, tid, 2)
    assert sorted(now) == [1, 2, 3, 4]
    assert {n: now[n] for n in (1, 2)} == {n: draft[n] for n in (1, 2)}
    assert (now[3]["answers"], now[4]["answers"]) == (["TRUE"], ["FALSE"])
    assert (items(h, tid, 1), items(h, me.other_test)) == (old, neighbour)
    assert [i["origin"] for i in key(h, me, tid).values()] == ["manual", "manual", "import", "import"]


@pytest.mark.parametrize(
    ("last", "added", "status"), [(0, 100, 200), (95, 5, 200), (95, 6, 409), (100, 1, 409)]
)
def test_a_test_holds_100_numbers_after_an_import(
    h: Harness, me: authoring.Teacher, last: int, added: int, status: int
) -> None:
    """The last number counts, not how many questions there are."""
    tid = make(h, me.cookie)
    assert save(h, me.cookie, tid, [WORDS | {"number": last}] if last else []).status == 200
    before = everything(h)
    res = send(h, me.cookie, tid, many(added))
    assert res.status == status
    if status == 200:
        assert max(q["number"] for q in questions(h, me, tid)) == last + added
    else:
        assert answer(res) == error(409, "too_many_questions")
        assert everything(h) == before


# ---- which error wins ----


def test_which_error_wins_on_import(h: Harness, me: authoring.Teacher) -> None:
    """Each request fails the named check and the ones after it."""

    def test(authored: str, status: str, approved: bool) -> str:
        tid = make(h, me.cookie, authoring=authored)
        assert save(h, me.cookie, tid, [WORDS | {"number": 100, "answers": ["moss"]}]).status == 200
        if approved:
            h.owner_rows(
                """update keys.answer_key_versions set approved_at = now(), approved_by = teacher_id
                   where test_id = %s""",
                (tid,),
            )
        h.owner_rows("update tests set status = %s where id = %s", (status, tid))
        return tid

    good = doc(group())
    published, archived = test("pdf", "published", True), test("pdf", "archived", True)
    pdf, approved = test("pdf", "draft", True), test("manual", "draft", True)
    full = test("manual", "draft", False)
    before = everything(h)
    for body in ({}, {"json": 1}, {"json": "x" * 1_000_001}):
        for cookie, tid in ((me.stranger, published), (me.cookie, pdf)):
            res = h.call(cookie, "POST", f"/api/tests/{tid}/import", body)
            assert answer(res) == error(400, "invalid_input")
        res = h.call(me.cookie, "POST", "/api/tests/import/validate", body)
        assert answer(res) == error(400, "invalid_input")
    # A bad document is refused before the test is looked up.
    for cookie, tid in ((me.stranger, published), (me.cookie, str(uuid4())), (me.cookie, published)):
        assert answer(send(h, cookie, tid, {})) == error(400, "import_invalid")
    for tid in (published, pdf, full):
        assert answer(send(h, me.stranger, tid, good)) == error(404, "not_found")
    assert answer(send(h, me.cookie, str(uuid4()), good)) == error(404, "not_found")
    assert answer(send(h, me.cookie, published, good)) == error(409, "test_locked")
    assert answer(send(h, me.cookie, archived, good)) == error(409, "test_locked")
    assert answer(send(h, me.cookie, pdf, good)) == error(409, "not_manual")
    assert answer(send(h, me.cookie, approved, good)) == error(409, "test_locked")
    assert answer(send(h, me.cookie, full, good)) == error(409, "too_many_questions")
    assert everything(h) == before


# ---- one transaction, one lock ----


@pytest.mark.parametrize(
    ("table", "event"),
    [
        ("sections", "insert"),
        ("questions", "insert"),
        ("keys.answer_key_items", "delete"),
        ("keys.answer_key_items", "insert"),
        ("audit_log", "insert"),
    ],
)
def test_when_one_step_fails_nothing_is_imported(
    h: Harness, me: authoring.Teacher, table: str, event: str
) -> None:
    tid = ready(h, me)
    h.owner_rows("delete from questions where test_id = %s and number = 2", (tid,))
    before = everything(h)
    client = TestClient(h.app, raise_server_exceptions=False)
    body = {"json": json.dumps(doc(group(), sections=2))}
    with broken(h, table, event):
        res = client.post(f"/api/tests/{tid}/import", json=body, headers={"cookie": me.cookie})
        assert (res.status_code, res.json()) == error(500, "internal_error")
    assert everything(h) == before
    assert send(h, me.cookie, tid, doc(group(), sections=2)).status == 200


@pytest.mark.parametrize(
    ("change", "status", "numbers"),
    [
        ("update tests set status = 'published' where id = %(id)s", 409, [1, 2]),
        ("update questions set number = 40 where test_id = %(id)s and number = 2", 200, [1, 40, 41]),
    ],
)
def test_an_import_waits_and_then_sees_the_change(
    h: Harness, me: authoring.Teacher, change: str, status: int, numbers: list[int]
) -> None:
    tid = ready(h, me)
    res = while_locked(
        h,
        "select 1 from tests where id = %(id)s for update",
        change,
        {"id": tid},
        lambda: send(h, me.cookie, tid, doc(group())),
    )
    assert res.status == status
    assert [q["number"] for q in questions(h, me, tid)] == numbers
