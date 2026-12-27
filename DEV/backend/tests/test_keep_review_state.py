"""#227: saving the questions reviews only what the teacher typed there, never an answer that came along."""

from typing import Any
from uuid import uuid4

import pytest
from fakes import make_pdf

from conftest import Harness, Result

Json = dict[str, Any]
Q1: Json = {"number": 1, "questionType": "tfng", "prompt": "Zorbs swim."}
Q2: Json = {"number": 2, "questionType": "multiple_choice", "prompt": "Pick", "options": ["red", "blue"]}
Q3: Json = {"number": 3, "questionType": "short_answer", "wordLimit": 2, "prompt": "They eat ___."}
KEY = {1: ["TREU"], 2: ["B"], 3: ["moss"]}
# What a key imported from a PDF looks like here: 1 is flagged, 2 waits for a review, 3 is reviewed.
IMPORTED = {1: ("TREU", False, True), 2: ("B", False, False), 3: ("moss", True, False)}
KEY_PDF = make_pdf(text=") Tj ET BT /F1 12 Tf 20 80 Td (".join(["1. TREU", "2. B"]))


@pytest.fixture(scope="module")
def cookie(h: Harness) -> str:
    h.create_user("keep-a@test.local", "teacher")
    return h.login("keep-a@test.local")


def save(h: Harness, cookie: str, tid: str, questions: list[Json]) -> Result:
    body = {"sections": [{"title": "Part", "body": "Text", "questions": questions}]}
    res = h.call(cookie, "PUT", f"/api/tests/{tid}/structure", body)
    assert res.status == 200, res.json
    return res


def create(h: Harness, cookie: str) -> str:
    body = {"title": "Zorbs", "sourceType": "self_authored", "testType": "course",
            "durationMinutes": 60, "authoring": "manual"}  # fmt: skip
    return str(h.call(cookie, "POST", "/api/tests", body).json["id"])


def state(h: Harness, cookie: str, tid: str) -> dict[int, tuple[str, bool, bool]]:
    items = h.call(cookie, "GET", f"/api/tests/{tid}/key").json["items"]
    return {i["number"]: ("; ".join(i["answers"]), i["reviewed"], i["flagged"]) for i in items}


def ids(h: Harness, cookie: str, tid: str) -> dict[int, str]:
    sections = h.call(cookie, "GET", f"/api/tests/{tid}").json["sections"]
    return {q["number"]: q["id"] for s in sections for q in s["questions"]}


def publish(h: Harness, cookie: str, tid: str) -> Any:
    return h.call(cookie, "POST", f"/api/tests/{tid}/publish")


@pytest.fixture
def tid(h: Harness, cookie: str) -> str:
    """Answers 1 and 2 come from a real import; the teacher typed 3."""
    tid = create(h, cookie)
    save(h, cookie, tid, [Q1, Q2, Q3 | {"answers": KEY[3]}])
    headers = {"content-type": "application/pdf", "cookie": cookie}
    h.client.cookies.clear()
    assert h.client.put(f"/api/tests/{tid}/key-source", content=KEY_PDF, headers=headers).status_code == 200
    assert h.call(cookie, "POST", f"/api/tests/{tid}/key/import").status == 200
    assert state(h, cookie, tid) == IMPORTED
    return tid


def page(h: Harness, cookie: str, tid: str) -> list[Json]:
    """What the open page sends when nothing was edited."""
    was = ids(h, cookie, tid)
    sent = [q | {"id": was[q["number"]], "answers": KEY[q["number"]]} for q in (Q1, Q2, Q3)]
    return [q | {"answerFrom": "stored"} for q in sent]


# ---- another question is edited ----


def test_sending_every_answer_back_reviews_none_of_them(h: Harness, cookie: str, tid: str) -> None:
    whole = [q | {"answers": KEY[q["number"]]} for q in (Q1, Q2, Q3 | {"prompt": "They eat only ___."})]
    before = h.call(cookie, "GET", f"/api/tests/{tid}/key").json["items"]
    save(h, cookie, tid, whole)
    assert h.call(cookie, "GET", f"/api/tests/{tid}/key").json["items"] == before
    assert publish(h, cookie, tid).json["blockers"] == ["unreviewed_answer", "answer_not_option"]


def test_the_page_edits_another_question(h: Harness, cookie: str, tid: str) -> None:
    before = h.call(cookie, "GET", f"/api/tests/{tid}/key").json["items"]
    one, two, three = page(h, cookie, tid)
    save(h, cookie, tid, [one, two, three | {"prompt": "They eat only ___."}])
    assert h.call(cookie, "GET", f"/api/tests/{tid}/key").json["items"] == before
    assert publish(h, cookie, tid).json["blockers"] == ["unreviewed_answer", "answer_not_option"]


# ---- answers typed beside their question ----


def test_a_changed_answer_is_reviewed_and_the_others_are_not(h: Harness, cookie: str, tid: str) -> None:
    one, two, three = page(h, cookie, tid)
    save(h, cookie, tid, [one | {"answers": ["TRUE"], "answerFrom": "typing"}, two, three])
    assert state(h, cookie, tid) == IMPORTED | {1: ("TRUE", True, False)}


def test_a_typed_test_is_published_without_a_second_review(h: Harness, cookie: str) -> None:
    """The page saves while the teacher is still writing: the answer first, its options after."""
    tid = create(h, cookie)
    new = Q2 | {"number": 1, "options": ["r"], "id": None, "answers": [], "answerFrom": "typing"}
    save(h, cookie, tid, [new])
    known = new | {"id": ids(h, cookie, tid)[1]}
    save(h, cookie, tid, [known | {"answers": ["B"]}])
    save(h, cookie, tid, [known | {"answers": ["B"], "answerFrom": "typed", "options": ["red", "blue"]}])
    assert state(h, cookie, tid) == {1: ("B", True, False)}
    assert publish(h, cookie, tid).status == 200


@pytest.mark.parametrize(
    ("before", "reviewed"),
    [(["Late", "Early"], True), (["i. Early", "ii. Late"], False)],  # "ii" was no option yet, or another one
)
def test_options_finished_on_a_later_visit(
    h: Harness, cookie: str, before: list[str], reviewed: bool
) -> None:
    tid = create(h, cookie)
    q = {"number": 1, "questionType": "matching_headings", "prompt": "Paragraph", "answers": ["ii"]}
    save(h, cookie, tid, [q | {"options": before}])
    known = q | {"id": ids(h, cookie, tid)[1], "answerFrom": "stored"}
    save(h, cookie, tid, [known | {"options": ["i. Late", "ii. Early"]}])
    assert state(h, cookie, tid) == {1: ("ii", reviewed, False)}


def test_typed_earlier_never_reviews_what_is_not_reviewed(h: Harness, cookie: str, tid: str) -> None:
    sent = [q | {"answerFrom": "typed"} for q in page(h, cookie, tid)]
    sent[1]["options"] = ["red", "blue", "green"]
    save(h, cookie, tid, sent)
    assert state(h, cookie, tid) == IMPORTED


# ---- what the answer means changes ----


@pytest.mark.parametrize("label", [{}, {"answerFrom": "stored"}])
@pytest.mark.parametrize(
    "change",
    [{"wordLimit": 1}, {"questionType": "sentence_completion"}, {"options": ["moss", "fern"]}],
)
def test_a_changed_question_needs_a_review_again(
    h: Harness, cookie: str, tid: str, change: Json, label: Json
) -> None:
    whole = [q | {"answers": KEY[q["number"]]} | label for q in (Q1, Q2, Q3 | change)]
    save(h, cookie, tid, whole)
    assert state(h, cookie, tid) == IMPORTED | {3: ("moss", False, False)}


# ---- the state stays with its question ----


def test_deleting_a_question_moves_the_state_with_the_others(h: Harness, cookie: str, tid: str) -> None:
    before = h.owner_rows("select id, number from questions where test_id = %s order by number", (tid,))
    _, two, three = page(h, cookie, tid)
    save(h, cookie, tid, [two | {"number": 1}, three | {"number": 2}])
    assert state(h, cookie, tid) == {1: IMPORTED[2], 2: IMPORTED[3]}
    assert ids(h, cookie, tid) == {1: str(before[1]["id"]), 2: str(before[2]["id"])}


def test_moved_and_added_questions(h: Harness, cookie: str, tid: str) -> None:
    one, two, three = page(h, cookie, tid)
    new = {"number": 2, "questionType": "tfng", "prompt": "New", "id": None}
    new |= {"answers": ["FALSE"], "answerFrom": "typing"}
    save(h, cookie, tid, [three | {"number": 1}, new, one | {"number": 3}, two | {"number": 4}])
    assert state(h, cookie, tid) == {
        1: IMPORTED[3], 2: ("FALSE", True, False), 3: IMPORTED[1], 4: IMPORTED[2],
    }  # fmt: skip


def test_where_the_answer_was_found_moves_too(h: Harness, cookie: str, tid: str) -> None:
    def source() -> dict[int, Any]:
        items = h.call(cookie, "GET", f"/api/tests/{tid}/key").json["items"]
        return {i["number"]: (i["origin"], i["sourcePage"], i["sourceBbox"]) for i in items}

    before = source()
    assert before[2][0] == "text_layer" and before[2][2]
    one, two, three = page(h, cookie, tid)
    save(h, cookie, tid, [two | {"number": 1}, one | {"number": 2}, three])
    assert source() == {1: before[2], 2: before[1], 3: before[3]}


def test_a_new_question_does_not_take_the_state_of_a_deleted_one(h: Harness, cookie: str, tid: str) -> None:
    one, two, _ = page(h, cookie, tid)
    new = Q3 | {"id": None, "answers": [], "answerFrom": "typing"}
    save(h, cookie, tid, [one, two, new])
    assert state(h, cookie, tid) == {1: IMPORTED[1], 2: IMPORTED[2]}


# ---- a stale page ----


def test_a_stale_page_neither_undoes_nor_reviews_an_answer(h: Harness, cookie: str, tid: str) -> None:
    stale = page(h, cookie, tid)
    items = [{"number": 1, "answers": ["FALSE"]}, {"number": 3, "answers": ["fern"]}]
    assert h.call(cookie, "PUT", f"/api/tests/{tid}/key/items", {"items": items}).status == 200
    save(h, cookie, tid, [stale[0], stale[1] | {"prompt": "Pick one"}, stale[2]])
    assert state(h, cookie, tid) == {1: ("FALSE", False, True), 2: IMPORTED[2], 3: ("fern", False, False)}
    # Typed on this page before the other change: still not a review of what is stored now.
    save(h, cookie, tid, [*stale[:2], stale[2] | {"answerFrom": "typed", "wordLimit": 3}])
    assert state(h, cookie, tid)[3] == ("fern", False, False)


def test_a_stale_page_brings_a_deleted_question_back_unreviewed(h: Harness, cookie: str, tid: str) -> None:
    stale = page(h, cookie, tid)
    save(h, cookie, tid, [stale[2] | {"number": 1}])
    for label in ("stored", "typed"):
        save(h, cookie, tid, [stale[0] | {"answerFrom": label}, stale[1] | {"answerFrom": label}, stale[2]])
        assert state(h, cookie, tid) == {1: ("TREU", False, False), 2: ("B", False, False), 3: IMPORTED[3]}
        save(h, cookie, tid, [stale[2] | {"number": 1}])


def test_ids_of_another_test_match_nothing_and_a_repeated_id_is_refused(
    h: Harness, cookie: str, tid: str
) -> None:
    other = create(h, cookie)
    save(h, cookie, other, [Q1 | {"answers": ["TRUE"]}])
    foreign = ids(h, cookie, other)[1]
    save(h, cookie, tid, [Q1 | {"id": foreign, "answers": ["TRUE"], "answerFrom": "stored"}])
    assert state(h, cookie, tid) == {1: ("TRUE", False, False)}
    assert ids(h, cookie, other)[1] == foreign != ids(h, cookie, tid)[1]
    assert state(h, cookie, other) == {1: ("TRUE", True, False)}
    twice = str(uuid4())
    body = {"sections": [{"title": "P", "questions": [Q1 | {"id": twice}, Q2 | {"id": twice}]}]}
    assert h.call(cookie, "PUT", f"/api/tests/{tid}/structure", body).status == 400
