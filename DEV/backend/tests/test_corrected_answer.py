"""#260, #255: an older answer of the Questions step never replaces one corrected later elsewhere."""

from typing import Any

import pytest
from fakes import make_pdf

from conftest import Harness

Json = dict[str, Any]
State = dict[int, tuple[str, bool, bool]]
PAGE, OTHER_PAGE = 2**53 - 1, 7
KEY_PDF = make_pdf(text="1. B")


@pytest.fixture(scope="module")
def cookie(h: Harness) -> str:
    h.create_user("corrected-a@test.local", "teacher")
    return h.login("corrected-a@test.local")


@pytest.fixture
def tid(h: Harness, cookie: str) -> str:
    """Question 1 has the answer C, typed on another page, and question 2 has none."""
    body = {"title": "Zorbs", "sourceType": "self_authored", "testType": "course",
            "durationMinutes": 60, "authoring": "manual"}  # fmt: skip
    tid = str(h.call(cookie, "POST", "/api/tests", body).json["id"])
    questions = [question("C"), question("", number=2, uid=2, answers=[])]
    save(h, cookie, tid, questions, 1, page=99)
    return tid


def question(answer: str, at: int = 0, revision: int = 0, **changes: Any) -> Json:
    q = {"id": None, "uid": 1, "number": 1, "questionType": "multiple_choice", "prompt": "Pick",
         "options": ["red", "blue", "green"], "answers": [answer], "answerFrom": "typing",
         "typedAt": {"number": at, "revision": revision}}  # fmt: skip
    return q | changes


def ids(h: Harness, cookie: str, tid: str) -> dict[int, str]:
    sections = h.call(cookie, "GET", f"/api/tests/{tid}").json["sections"]
    return {q["number"]: q["id"] for s in sections for q in s["questions"]}


def save(
    h: Harness, cookie: str, tid: str, questions: list[Json], number: int, page: int | None = PAGE
) -> Json:
    body: Json = {"sections": [{"title": "Part", "body": "Text", "questions": questions}]}
    if page is not None:
        body["save"] = {"page": page, "number": number}
    res = h.call(cookie, "PUT", f"/api/tests/{tid}/structure", body)
    assert res.status == 200, res.json
    return dict(res.json)


def pick(h: Harness, cookie: str, tid: str, answer: str, number: int, **q: Any) -> Json:
    """Saves question 1 with this answer, and question 2 as it is."""
    page = q.pop("page", PAGE)
    was = q.pop("ids", None) or ids(h, cookie, tid)
    two = question("", id=was[2], number=2, uid=2, answers=[], answerFrom="stored")
    return save(h, cookie, tid, [question(answer, **{"id": was[1]} | q), two], number, page)


def correct(
    h: Harness, cookie: str, tid: str, answer: str, at: int | None, page: int = PAGE, number: int = 1
) -> None:
    body: Json = {"items": [{"number": number, "answers": [answer]}]}
    if at is not None:
        body["save"] = {"page": page, "number": at}
    assert h.call(cookie, "PUT", f"/api/tests/{tid}/key/items", body).status == 200


def review(h: Harness, cookie: str, tid: str, answer: str) -> None:
    body = {"items": [{"number": 1, "answers": [answer]}]}
    assert h.call(cookie, "POST", f"/api/tests/{tid}/key/review", body).status == 200


def import_key(h: Harness, cookie: str, tid: str) -> None:
    h.owner_rows(
        """update keys.answer_key_items set origin = 'text_layer', reviewed_at = null, reviewed_by = null
           where version_id in (select id from keys.answer_key_versions where test_id = %s)""",
        (tid,),
    )
    headers = {"content-type": "application/pdf", "cookie": cookie}
    h.client.cookies.clear()
    assert h.client.put(f"/api/tests/{tid}/key-source", content=KEY_PDF, headers=headers).status_code == 200
    assert h.call(cookie, "POST", f"/api/tests/{tid}/key/import").json["filled"] == 1


def key(h: Harness, cookie: str, tid: str) -> Json:
    return dict(h.call(cookie, "GET", f"/api/tests/{tid}/key").json)


def state(h: Harness, cookie: str, tid: str) -> State:
    """Answer, reviewed, flagged."""
    return {
        i["number"]: ("; ".join(i["answers"]), i["reviewed"], i["flagged"])
        for i in key(h, cookie, tid)["items"]
    }


# ---- typed in step 2, corrected in step 3, on one page ----


@pytest.mark.parametrize("first", ["never arrives", "arrives before the correction"])
def test_an_answer_sent_again_does_not_undo_the_correction(
    h: Harness, cookie: str, tid: str, first: str
) -> None:
    if first != "never arrives":
        pick(h, cookie, tid, "A", 1)
    correct(h, cookie, tid, "B", 2)
    saved = pick(h, cookie, tid, "A", 3, prompt="Pick one")
    assert saved["keptAnswers"] == [{"number": 1, "answers": ["B"]}]
    assert saved["sections"][0]["questions"][0]["prompt"] == "Pick one"
    assert state(h, cookie, tid) == {1: ("B", False, False)}


def test_the_only_save_lands_after_a_reviewed_correction(h: Harness, cookie: str, tid: str) -> None:
    correct(h, cookie, tid, "B", 2)
    review(h, cookie, tid, "B")
    saved = pick(h, cookie, tid, "A", 1, options=["red", "blue", "green"], prompt="Pick one")
    assert saved["sections"][0]["questions"][0]["prompt"] == "Pick one"
    assert state(h, cookie, tid) == {1: ("B", True, False)}


def test_the_teacher_picks_the_old_answer_again(h: Harness, cookie: str, tid: str) -> None:
    correct(h, cookie, tid, "B", 2)
    pick(h, cookie, tid, "A", 3)
    saved = pick(h, cookie, tid, "A", 4, at=3)
    assert "keptAnswers" not in saved
    assert state(h, cookie, tid) == {1: ("A", True, False)}
    correct(h, cookie, tid, "B", 5)
    assert state(h, cookie, tid) == {1: ("B", False, False)}
    pick(h, cookie, tid, "A", 6, at=4)
    assert state(h, cookie, tid) == {1: ("B", False, False)}


def test_a_pick_after_a_slow_correction_is_the_newer_one(h: Harness, cookie: str, tid: str) -> None:
    """The correction lands while step 2 is open again: the page read the key before it."""
    correct(h, cookie, tid, "B", 2)
    pick(h, cookie, tid, "A", 3, at=2, revision=0)
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_an_answer_cleared_before_the_correction_stays_corrected(h: Harness, cookie: str, tid: str) -> None:
    """Another type empties the answer. The correction was typed for the old type, so it needs a review."""
    correct(h, cookie, tid, "B", 2)
    review(h, cookie, tid, "B")
    pick(h, cookie, tid, "", 1, answers=[], questionType="tfng", options=[])
    assert state(h, cookie, tid) == {1: ("B", False, False)}


def test_the_same_answer_typed_in_both_steps_is_reviewed(h: Harness, cookie: str, tid: str) -> None:
    correct(h, cookie, tid, "B", 2)
    pick(h, cookie, tid, "B", 3)
    assert state(h, cookie, tid) == {1: ("B", True, False)}


def test_what_the_page_only_holds_is_answered_with_what_is_stored(h: Harness, cookie: str, tid: str) -> None:
    pick(h, cookie, tid, "A", 1)
    correct(h, cookie, tid, "B", 2)
    for label in ("typed", "stored"):
        saved = pick(h, cookie, tid, "A", 3 if label == "typed" else 4, answerFrom=label)
        assert saved["keptAnswers"] == [{"number": 1, "answers": ["B"]}]
    assert state(h, cookie, tid) == {1: ("B", False, False)}


# ---- the answer follows its question ----


def test_questions_deleted_and_moved(h: Harness, cookie: str, tid: str) -> None:
    was = ids(h, cookie, tid)
    correct(h, cookie, tid, "B", 2)
    correct(h, cookie, tid, "C", 3, number=2)
    two = question("A", id=was[2], uid=2, number=1)
    new = question("A", at=3, uid=5, number=2)
    save(h, cookie, tid, [two, new, question("A", id=was[1], number=3)], 4)
    assert state(h, cookie, tid) == {1: ("C", False, False), 2: ("A", True, False), 3: ("B", False, False)}


def test_a_question_that_is_new_to_the_page(h: Harness, cookie: str, tid: str) -> None:
    """It was saved, but the page never got the answer with its id."""
    was = ids(h, cookie, tid)
    old = [question("", id=was[n], number=n, uid=n, answers=["C"], answerFrom="stored") for n in (1, 2)]
    old[1]["answers"] = []
    new = question("A", uid=9, number=3)
    save(h, cookie, tid, [*old, new], 1)
    made = ids(h, cookie, tid)[3]
    correct(h, cookie, tid, "B", 2, number=3)
    # 1 is deleted in the meantime, so the new question has another number.
    save(h, cookie, tid, [old[1] | {"number": 1}, new | {"number": 2}], 3)
    assert state(h, cookie, tid) == {2: ("B", False, False)}
    assert ids(h, cookie, tid)[2] == made


def test_two_pages_and_two_tests_never_share_a_new_question(h: Harness, cookie: str, tid: str) -> None:
    first = save(h, cookie, tid, [question("A")], 1)["sections"][0]["questions"][0]["id"]
    second = save(h, cookie, tid, [question("A")], 1, OTHER_PAGE)["sections"][0]["questions"][0]["id"]
    assert first != second
    body = {"title": "Two", "sourceType": "self_authored", "testType": "course",
            "durationMinutes": 60, "authoring": "manual"}  # fmt: skip
    other = str(h.call(cookie, "POST", "/api/tests", body).json["id"])
    third = save(h, cookie, other, [question("A")], 1, OTHER_PAGE)["sections"][0]["questions"][0]["id"]
    assert third != second


# ---- nobody can tell which answer is newer ----


@pytest.mark.parametrize("reviewed", [False, True])
def test_an_answer_that_lands_after_an_import_does_not_replace_it(
    h: Harness, cookie: str, tid: str, reviewed: bool
) -> None:
    import_key(h, cookie, tid)
    if reviewed:
        review(h, cookie, tid, "B")
    saved = pick(h, cookie, tid, "A", 9, at=8)
    assert saved["keptAnswers"] == [{"number": 1, "answers": ["B"]}]
    assert state(h, cookie, tid) == {1: ("B", False, False)}
    revision = key(h, cookie, tid)["keyRevision"]
    pick(h, cookie, tid, "A", 10, at=9, revision=revision)  # the teacher has seen B
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_a_page_that_had_not_seen_the_correction_of_another_page(h: Harness, cookie: str, tid: str) -> None:
    """The last save wins, as between any two pages, but it is not reviewed, also when it is sent again."""
    correct(h, cookie, tid, "B", 2, OTHER_PAGE)
    review(h, cookie, tid, "B")
    for number in (5, 6):
        pick(h, cookie, tid, "A", number, at=4)
        assert state(h, cookie, tid) == {1: ("A", False, True)}
    pick(h, cookie, tid, "C", 7, at=6, revision=key(h, cookie, tid)["keyRevision"])
    assert state(h, cookie, tid) == {1: ("C", True, False)}


def test_an_empty_answer_never_deletes_a_correction_the_page_had_not_seen(
    h: Harness, cookie: str, tid: str
) -> None:
    correct(h, cookie, tid, "B", 2, OTHER_PAGE)
    review(h, cookie, tid, "B")
    saved = pick(h, cookie, tid, "", 5, at=4, answers=[])
    assert saved["keptAnswers"] == [{"number": 1, "answers": ["B"]}]
    assert state(h, cookie, tid) == {1: ("B", False, False)}
    pick(h, cookie, tid, "", 6, at=5, answers=[], revision=key(h, cookie, tid)["keyRevision"])
    assert state(h, cookie, tid) == {}


def test_a_page_that_cannot_say_when_an_answer_was_typed_only_holds_it(
    h: Harness, cookie: str, tid: str
) -> None:
    """A page that sends `uid` always knows. Whatever it is, such an answer never replaces a stored one."""
    review(h, cookie, tid, "C")
    saved = pick(h, cookie, tid, "A", 3, typedAt=None)
    assert saved["keptAnswers"] == [{"number": 1, "answers": ["C"]}]
    assert state(h, cookie, tid) == {1: ("C", True, False)}


def test_a_page_that_had_seen_the_correction_of_another_page(h: Harness, cookie: str, tid: str) -> None:
    correct(h, cookie, tid, "B", 200, OTHER_PAGE)
    pick(h, cookie, tid, "A", 1, revision=key(h, cookie, tid)["keyRevision"])
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_the_revision_goes_up_with_each_correction_only(h: Harness, cookie: str, tid: str) -> None:
    assert key(h, cookie, tid)["keyRevision"] == 0
    correct(h, cookie, tid, "B", 2)
    correct(h, cookie, tid, "A", None)
    pick(h, cookie, tid, "B", 3, at=3, revision=2)
    assert key(h, cookie, tid)["keyRevision"] == 2


# ---- pages opened before this, and wrong input ----


@pytest.mark.parametrize("page", [PAGE, None])
def test_an_old_page_saves_as_before(h: Harness, cookie: str, tid: str, page: int | None) -> None:
    correct(h, cookie, tid, "B", None)
    pick(h, cookie, tid, "A", 1, typedAt=None, uid=None, page=page)
    assert state(h, cookie, tid) == {1: ("A", True, False)}


@pytest.mark.parametrize("wrong", [{"typedAt": {"number": 1}}, {"typedAt": {"number": -1, "revision": 0}},
                                   {"typedAt": {"number": 0, "revision": 2**31}}, {"uid": 0},
                                   {"uid": "1"}, {"uid": 2**53}])  # fmt: skip
def test_malformed_values_are_refused(h: Harness, cookie: str, tid: str, wrong: Json) -> None:
    body = {"sections": [{"title": "Part", "questions": [question("A") | wrong]}]}
    assert h.call(cookie, "PUT", f"/api/tests/{tid}/structure", body).status == 400


def test_a_repeated_uid_is_refused(h: Harness, cookie: str, tid: str) -> None:
    body = {"sections": [{"title": "Part", "questions": [question("A"), question("A", number=2)]}]}
    assert h.call(cookie, "PUT", f"/api/tests/{tid}/structure", body).status == 400
