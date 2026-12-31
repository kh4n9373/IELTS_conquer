"""#260, #255, #261: an older answer never replaces a newer one, nor reaches another question."""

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


# ---- #261: two saves of step 3, and an approval, in any order of arrival ----


def approve(h: Harness, cookie: str, tid: str, answer: str, at: int | None, **more: Any) -> int:
    """One question approved on the key page: the page says when, and which question."""
    page, number, all_at_once = more.pop("page", PAGE), more.pop("number", 1), more.pop("all_at_once", False)
    body: Json = {"items": [{"number": number, "answers": [answer]} | more]}
    if at is not None:
        body["all" if all_at_once else "save"] = {"page": page, "number": at}
    return h.call(cookie, "POST", f"/api/tests/{tid}/key/review", body).status


@pytest.mark.parametrize("approved", [False, True])
def test_an_older_correction_that_lands_last_is_not_written(
    h: Harness, cookie: str, tid: str, approved: bool
) -> None:
    correct(h, cookie, tid, "B", 2)
    if approved:
        assert approve(h, cookie, tid, "B", None) == 200
    before = key(h, cookie, tid)
    correct(h, cookie, tid, "A", 1)
    assert key(h, cookie, tid) == before
    assert state(h, cookie, tid) == {1: ("B", approved, False)}
    correct(h, cookie, tid, "C", 3)  # the page goes on
    assert state(h, cookie, tid) == {1: ("C", False, False)}


def test_a_correction_delivered_twice_keeps_its_review(h: Harness, cookie: str, tid: str) -> None:
    correct(h, cookie, tid, "B", 2)
    assert approve(h, cookie, tid, "B", 3) == 200
    correct(h, cookie, tid, "B", 2)
    assert state(h, cookie, tid) == {1: ("B", True, False)}


def test_only_the_older_answers_of_a_correction_are_left_out(h: Harness, cookie: str, tid: str) -> None:
    correct(h, cookie, tid, "B", 2)
    correct(h, cookie, tid, "A", 1, number=2)  # another question: nothing newer is known about it
    assert state(h, cookie, tid) == {1: ("B", False, False), 2: ("A", False, False)}
    both = {"items": [{"number": n, "answers": ["C"]} for n in (1, 2)], "save": {"page": PAGE, "number": 2}}
    assert h.call(cookie, "PUT", f"/api/tests/{tid}/key/items", both).status == 200
    assert state(h, cookie, tid) == {1: ("B", False, False), 2: ("C", False, False)}


def test_a_slow_correction_never_replaces_a_newer_answer_of_step_2(h: Harness, cookie: str, tid: str) -> None:
    pick(h, cookie, tid, "B", 2, at=1)  # typed after the page had sent its correction 1
    correct(h, cookie, tid, "A", 1)
    assert state(h, cookie, tid) == {1: ("B", True, False)}
    correct(h, cookie, tid, "C", 3)
    assert state(h, cookie, tid) == {1: ("C", False, False)}


def test_between_two_pages_the_last_correction_to_arrive_wins_unreviewed(
    h: Harness, cookie: str, tid: str
) -> None:
    correct(h, cookie, tid, "B", 9, OTHER_PAGE)
    assert approve(h, cookie, tid, "B", 10, page=OTHER_PAGE) == 200
    correct(h, cookie, tid, "A", 1)
    assert state(h, cookie, tid) == {1: ("A", False, False)}


def test_the_answer_typed_again_in_step_3_beats_a_slow_save_of_step_2(
    h: Harness, cookie: str, tid: str
) -> None:
    """Step 3 still shows C. The teacher types C again while the save of A is on its way."""
    correct(h, cookie, tid, "C", 2)
    pick(h, cookie, tid, "A", 1)
    assert state(h, cookie, tid) == {1: ("C", True, False)}  # C was reviewed and did not change


@pytest.mark.parametrize("corrected", [False, True])
def test_an_approved_answer_beats_a_slow_save_of_step_2(
    h: Harness, cookie: str, tid: str, corrected: bool
) -> None:
    if corrected:
        correct(h, cookie, tid, "C", 1, OTHER_PAGE)
    assert approve(h, cookie, tid, "C", 3) == 200
    revision = key(h, cookie, tid)["keyRevision"]
    saved = pick(h, cookie, tid, "A", 2, at=1, revision=revision, prompt="Pick one")
    assert saved["keptAnswers"] == [{"number": 1, "answers": ["C"]}]
    assert saved["sections"][0]["questions"][0]["prompt"] == "Pick one"
    assert state(h, cookie, tid) == {1: ("C", True, False)}
    pick(h, cookie, tid, "A", 4, at=3, revision=revision)  # picked again after the approval
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_an_approval_after_the_save_of_step_2_landed_approves_neither(
    h: Harness, cookie: str, tid: str
) -> None:
    pick(h, cookie, tid, "A", 1)
    assert state(h, cookie, tid) == {1: ("A", True, False)}
    assert approve(h, cookie, tid, "C", 2) == 409
    assert state(h, cookie, tid) == {1: ("A", False, False)}


@pytest.mark.parametrize("who", ["an approval from before the pick", "another page", "all at once"])
def test_a_refused_approval_that_is_not_newer_changes_nothing(
    h: Harness, cookie: str, tid: str, who: str
) -> None:
    pick(h, cookie, tid, "A", 3, at=2)
    at = {"an approval from before the pick": 1, "another page": 9, "all at once": None}[who]
    page = OTHER_PAGE if who == "another page" else PAGE
    assert approve(h, cookie, tid, "C", at, page=page) == 409
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_a_slow_approval_does_not_make_a_correction_look_older(h: Harness, cookie: str, tid: str) -> None:
    correct(h, cookie, tid, "B", 4)
    assert approve(h, cookie, tid, "B", 2) == 200
    correct(h, cookie, tid, "A", 3)
    assert state(h, cookie, tid) == {1: ("B", True, False)}


def test_a_late_save_of_the_same_answer_never_makes_a_correction_look_older(
    h: Harness, cookie: str, tid: str
) -> None:
    """A is picked (slow), then B (lost). Step 3 says A. The first save lands and step 2 sends B again."""
    correct(h, cookie, tid, "A", 3)
    pick(h, cookie, tid, "A", 1)
    pick(h, cookie, tid, "B", 4, at=1)
    assert state(h, cookie, tid)[1][0] == "A"


def test_a_late_save_of_the_same_answer_never_makes_an_approval_look_older(
    h: Harness, cookie: str, tid: str
) -> None:
    """A is picked (slow). Step 3 says B (slow), then A, and A is approved. The pick lands, then B."""
    correct(h, cookie, tid, "A", 3)
    assert approve(h, cookie, tid, "A", 4) == 200
    pick(h, cookie, tid, "A", 1)
    correct(h, cookie, tid, "B", 2)
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_an_old_pick_never_replaces_a_correction_another_page_approved(
    h: Harness, cookie: str, tid: str
) -> None:
    """The other page can be the same tab after a reload."""
    correct(h, cookie, tid, "B", 2)
    assert approve(h, cookie, tid, "B", 1, page=OTHER_PAGE) == 200
    saved = pick(h, cookie, tid, "A", 1)
    assert saved["keptAnswers"] == [{"number": 1, "answers": ["B"]}]
    assert state(h, cookie, tid) == {1: ("B", True, False)}


@pytest.mark.parametrize("together", [False, True])
def test_an_old_pick_is_not_approved_over_an_answer_another_page_approved(
    h: Harness, cookie: str, tid: str, together: bool
) -> None:
    """#353: that page had not seen the approval. Its pick is written, as between two pages, but flagged."""
    # "Approve all" does not say from which page, so it may also be this one, before or after a reload.
    assert approve(h, cookie, tid, "C", None if together else 1, page=OTHER_PAGE) == 200
    pick(h, cookie, tid, "A", 1)
    assert state(h, cookie, tid) == {1: ("A", False, True)}
    pick(h, cookie, tid, "B", 2, at=1, revision=key(h, cookie, tid)["keyRevision"])
    assert state(h, cookie, tid) == {1: ("B", True, False)}


@pytest.mark.parametrize("arrived", [True, False])
def test_an_answer_turned_down_by_a_refused_approval_is_not_approved_when_sent_again(
    h: Harness, cookie: str, tid: str, arrived: bool
) -> None:
    """#354: the page never heard that A was saved. The teacher approved C, and then opens step 2 again."""
    if arrived:
        pick(h, cookie, tid, "A", 1)
    else:  # refused because of another page
        correct(h, cookie, tid, "B", 1, OTHER_PAGE)
    assert approve(h, cookie, tid, "C", 2) == 409
    revision = key(h, cookie, tid)["keyRevision"]
    for number in (3, 4):
        pick(h, cookie, tid, "A", number, at=0, revision=revision)
        assert state(h, cookie, tid) == {1: ("A", False, False)}
    pick(h, cookie, tid, "A", 6, at=5, revision=revision)  # picked again
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_a_refused_approval_does_not_drop_a_correction_from_before_it(
    h: Harness, cookie: str, tid: str
) -> None:
    """A, then C typed in step 3 and approved. The approval arrives before C and is refused."""
    correct(h, cookie, tid, "A", 1)
    assert approve(h, cookie, tid, "C", 3) == 409
    correct(h, cookie, tid, "C", 2)
    assert state(h, cookie, tid) == {1: ("C", False, False)}


def test_a_late_approval_does_not_make_a_newer_pick_look_older(h: Harness, cookie: str, tid: str) -> None:
    pick(h, cookie, tid, "A", 3, at=2)
    assert approve(h, cookie, tid, "A", 1) == 200
    assert approve(h, cookie, tid, "B", 2) == 409
    assert state(h, cookie, tid) == {1: ("A", True, False)}


@pytest.mark.parametrize("all_at_once", [True, False])
def test_a_refused_approval_takes_back_the_one_this_page_gave_before(
    h: Harness, cookie: str, tid: str, all_at_once: bool
) -> None:
    correct(h, cookie, tid, "A", 1)
    assert approve(h, cookie, tid, "A", None if all_at_once else 2) == 200
    assert approve(h, cookie, tid, "B", 3) == 409
    assert state(h, cookie, tid) == {1: ("A", False, False)}


def test_an_approval_after_a_refused_one_is_not_undone_by_an_answer_sent_again(
    h: Harness, cookie: str, tid: str
) -> None:
    pick(h, cookie, tid, "A", 1)
    assert approve(h, cookie, tid, "C", 2) == 409
    revision = key(h, cookie, tid)["keyRevision"]
    assert approve(h, cookie, tid, "A", None) == 200
    pick(h, cookie, tid, "A", 4, at=0, revision=revision + 1)
    assert state(h, cookie, tid) == {1: ("A", True, False)}


@pytest.mark.parametrize("all_at_once", [False, True])
@pytest.mark.parametrize("imported", [True, False])
def test_an_answer_picked_after_this_page_approved_another_one(
    h: Harness, cookie: str, tid: str, imported: bool, all_at_once: bool
) -> None:
    """The approval was still on its way when step 2 was opened, so the page read the key before it."""
    if imported:
        import_key(h, cookie, tid)
    revision = key(h, cookie, tid)["keyRevision"]
    approved = "B" if imported else "C"
    assert approve(h, cookie, tid, approved, 1, all_at_once=all_at_once) == 200
    assert "keptAnswers" not in pick(h, cookie, tid, "A", 2, at=1, revision=revision)
    assert state(h, cookie, tid) == {1: ("A", True, False)}


@pytest.mark.parametrize("all_at_once", [False, True])
@pytest.mark.parametrize("page", [OTHER_PAGE, None])
def test_an_answer_picked_while_another_page_approved_the_import(
    h: Harness, cookie: str, tid: str, page: int | None, all_at_once: bool
) -> None:
    import_key(h, cookie, tid)
    revision = key(h, cookie, tid)["keyRevision"]
    at = None if page is None else 1
    for _ in range(2):  # the second time the row no longer says that it is an import
        assert approve(h, cookie, tid, "B", at, page=page, all_at_once=all_at_once) == 200
    pick(h, cookie, tid, "A", 2, at=1, revision=revision)
    assert state(h, cookie, tid) == {1: ("A", False, True)}


@pytest.mark.parametrize("page", [PAGE, OTHER_PAGE])
def test_an_older_pick_is_not_approved_after_all_were(h: Harness, cookie: str, tid: str, page: int) -> None:
    """Approving all does not say that the older pick is unwanted: it is written, and waits for a review."""
    import_key(h, cookie, tid)
    revision = key(h, cookie, tid)["keyRevision"]
    assert approve(h, cookie, tid, "B", 2, page=page, all_at_once=True) == 200
    pick(h, cookie, tid, "A", 1, revision=revision)
    assert state(h, cookie, tid) == {1: ("A", False, True)}


@pytest.mark.parametrize("all_at_once", [False, True])
def test_an_import_the_page_had_not_seen_stays_after_another_page_approved_it(
    h: Harness, cookie: str, tid: str, all_at_once: bool
) -> None:
    revision = key(h, cookie, tid)["keyRevision"]
    import_key(h, cookie, tid)
    for at in (1, 2):
        assert approve(h, cookie, tid, "B", at, page=OTHER_PAGE, all_at_once=all_at_once) == 200
    pick(h, cookie, tid, "A", 2, at=1, revision=revision)
    assert state(h, cookie, tid) == {1: ("B", False, False)}


def test_an_answer_sent_again_does_not_take_over_the_approval_of_another_page(
    h: Harness, cookie: str, tid: str
) -> None:
    """A was turned down here, then approved on another page. A refusal here does not take that back."""
    pick(h, cookie, tid, "A", 1)
    assert approve(h, cookie, tid, "C", 2) == 409
    assert approve(h, cookie, tid, "A", 1, page=OTHER_PAGE) == 200
    pick(h, cookie, tid, "A", 4, at=0, revision=key(h, cookie, tid)["keyRevision"])
    assert approve(h, cookie, tid, "C", 5) == 409
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_a_pick_after_a_refused_approval_replaces_an_import_the_page_had_typed_too(
    h: Harness, cookie: str, tid: str
) -> None:
    """The import gives B, as the page did. The teacher then approves A, which is refused, and picks it."""
    revision = key(h, cookie, tid)["keyRevision"]
    import_key(h, cookie, tid)
    assert approve(h, cookie, tid, "A", 2) == 409
    pick(h, cookie, tid, "B", 1, revision=revision)
    assert state(h, cookie, tid) == {1: ("B", False, False)}
    pick(h, cookie, tid, "A", 3, at=2, revision=revision)
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_an_import_typed_again_is_an_answer_of_that_page_also_after_a_refused_approval(
    h: Harness, cookie: str, tid: str
) -> None:
    """Two pages typed after the import, so between them the last one to arrive is written."""
    revision = key(h, cookie, tid)["keyRevision"]
    import_key(h, cookie, tid)
    assert approve(h, cookie, tid, "C", 3, page=OTHER_PAGE) == 409
    seen = key(h, cookie, tid)["keyRevision"]
    pick(h, cookie, tid, "B", 2, at=1, revision=seen, page=OTHER_PAGE)
    assert state(h, cookie, tid) == {1: ("B", False, False)}
    pick(h, cookie, tid, "A", 1, revision=revision)
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_an_approval_after_a_refused_one_lets_the_answer_follow_its_options(
    h: Harness, cookie: str, tid: str
) -> None:
    """The save of A was never confirmed, so it comes again with the options the teacher changed."""
    pick(h, cookie, tid, "A", 1)
    assert approve(h, cookie, tid, "C", 2) == 409
    assert approve(h, cookie, tid, "A", 3) == 200
    pick(h, cookie, tid, "A", 4, at=0, options=["pink", "blue", "green"])
    assert state(h, cookie, tid) == {1: ("A", True, False)}


def test_a_pick_from_before_an_approval_stays_out_when_another_page_wrote_since(
    h: Harness, cookie: str, tid: str
) -> None:
    assert approve(h, cookie, tid, "C", 2) == 200
    correct(h, cookie, tid, "B", 1, OTHER_PAGE)
    pick(h, cookie, tid, "A", 1)
    assert state(h, cookie, tid) == {1: ("B", False, False)}


def test_a_page_keeps_its_own_order_when_another_one_wrote_in_between(
    h: Harness, cookie: str, tid: str
) -> None:
    correct(h, cookie, tid, "B", 2)
    correct(h, cookie, tid, "C", 1, OTHER_PAGE)
    correct(h, cookie, tid, "A", 1)
    pick(h, cookie, tid, "A", 1)
    assert state(h, cookie, tid) == {1: ("C", False, False)}


def test_an_answer_cleared_in_step_2_is_not_brought_back(h: Harness, cookie: str, tid: str) -> None:
    pick(h, cookie, tid, "", 2, at=1, answers=[])
    correct(h, cookie, tid, "A", 1)
    assert state(h, cookie, tid) == {}


# ---- #261: an answer reaches the question it was typed for ----


def renumber(h: Harness, cookie: str, tid: str, number: int = 1, **more: Any) -> dict[int, str]:
    """Deletes question 1, so question 2 becomes question 1. Returns the ids from before."""
    was = ids(h, cookie, tid)
    two = question("", id=was[2], uid=2, answers=[], answerFrom="stored")
    save(h, cookie, tid, [two], number, **more)
    return was


def send_items(h: Harness, cookie: str, tid: str, *items: Json, **more: Any) -> Any:
    return h.call(cookie, "PUT", f"/api/tests/{tid}/key/items", {"items": list(items), **more})


def test_a_correction_and_an_approval_follow_the_question(h: Harness, cookie: str, tid: str) -> None:
    was = renumber(h, cookie, tid)
    item = {"number": 2, "id": was[2], "answers": ["B"]}
    assert send_items(h, cookie, tid, item, save={"page": PAGE, "number": 2}).status == 200
    assert state(h, cookie, tid) == {1: ("B", False, False)}
    assert approve(h, cookie, tid, "B", 3, number=2, id=was[2]) == 200
    assert state(h, cookie, tid) == {1: ("B", True, False)}


def test_what_is_meant_for_a_deleted_question_is_refused(h: Harness, cookie: str, tid: str) -> None:
    was = renumber(h, cookie, tid)
    two = {"number": 2, "id": was[2], "answers": ["B"]}
    gone = {"number": 1, "id": was[1], "answers": ["B"]}
    assert send_items(h, cookie, tid, two).status == 200
    before = key(h, cookie, tid)
    for items in ([gone], [two | {"answers": ["C"]}, gone]):
        res = send_items(h, cookie, tid, *items)
        assert (res.status, res.json) == (409, {"error": "question_gone"})
    # The question that has its number now holds the same answer. It is still not approved.
    assert approve(h, cookie, tid, "B", 3, id=was[1]) == 409
    assert key(h, cookie, tid) == before


def test_the_question_of_another_test_is_refused(h: Harness, cookie: str, tid: str) -> None:
    body = {"title": "Two", "sourceType": "self_authored", "testType": "course",
            "durationMinutes": 60, "authoring": "manual"}  # fmt: skip
    other = str(h.call(cookie, "POST", "/api/tests", body).json["id"])
    save(h, cookie, other, [question("A")], 1)
    item = {"number": 1, "id": ids(h, cookie, other)[1], "answers": ["B"]}
    assert send_items(h, cookie, tid, item).json == {"error": "question_gone"}
    assert state(h, cookie, other) == {1: ("A", True, False)}
    assert state(h, cookie, tid) == {1: ("C", True, False)}


def test_two_answers_for_one_question_are_refused(h: Harness, cookie: str, tid: str) -> None:
    one = ids(h, cookie, tid)[1]
    items = [{"number": n, "id": one, "answers": ["B"]} for n in (1, 2)]
    assert send_items(h, cookie, tid, *items).status == 400
    assert state(h, cookie, tid) == {1: ("C", True, False)}


def test_a_page_that_knows_only_numbers_is_refused_once_they_moved(
    h: Harness, cookie: str, tid: str
) -> None:
    """A page opened before this sends no ids. It may not know that its question has another number now."""
    correct(h, cookie, tid, "B", 1, number=2)
    correct(h, cookie, tid, "B", 2)
    renumber(h, cookie, tid, 3)
    before = key(h, cookie, tid)
    res = send_items(h, cookie, tid, {"number": 1, "answers": ["A"]}, save={"page": PAGE, "number": 4})
    assert (res.status, res.json) == (409, {"error": "key_changed"})
    assert approve(h, cookie, tid, "B", None) == 409
    assert key(h, cookie, tid) == before
    # A pasted list names the questions by their number on purpose.
    pasted = h.call(cookie, "PUT", f"/api/tests/{tid}/key/items", {"pasted": "1. A"})
    assert (pasted.status, state(h, cookie, tid)) == (200, {1: ("A", False, False)})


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
