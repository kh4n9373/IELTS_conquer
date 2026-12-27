"""A key that is none of the choices of a multiple choice or TRUE/FALSE question marks everyone wrong."""

import itertools
import random
from typing import Any

import pytest
from fakes import make_pdf
from test_exam_keys import make
from test_exam_keys import structure as ranges
from test_explain_db import assign, typed_test
from test_explain_review import submit
from test_key_import import post, put_key
from test_manual_tests import blockers, create, structure
from test_matching_labels import correct, email, result

from conftest import Harness
from npa_api.authoring.domain.key_import import KeyDraft, decide
from npa_api.grading.domain.rules import GradableQuestion, grade
from npa_api.shared.domain.answers import choices, pickable

COLOURS = ["red", "blue", "green", "black"]
CASES = [
    ("multiple_choice", COLOURS, "D", True),
    ("multiple_choice", COLOURS, "d.", True),
    ("multiple_choice", COLOURS, "F", False),
    ("multiple_choice", COLOURS, "blue", False),  # the whole option: never guessed
    ("multiple_choice", COLOURS, "A, B", False),
    ("multiple_choice_multi", COLOURS, "a,c", True),
    ("multiple_choice_multi", COLOURS, "C", True),  # how many letters to choose is not stored
    ("multiple_choice_multi", COLOURS, "A, B, C, D", True),
    ("multiple_choice_multi", COLOURS, "A, F", False),
    ("multiple_choice_multi", COLOURS, "blue", False),
    ("multiple_choice_multi", COLOURS, "1", False),
    ("tfng", [], "not given", True),
    ("tfng", [], "T", True),
    ("tfng", [], "TREU", False),
    ("tfng", [], "YES", False),
    ("tfng", [], "NG", False),  # a student who writes NOT GIVEN is marked wrong
    ("ynng", [], "Y", True),
    ("ynng", [], "TRUE", False),
]


def question(kind: str, options: list[str], number: int = 1) -> dict[str, Any]:
    return {"number": number, "questionType": kind, "prompt": f"Question {number}", "options": options}


@pytest.fixture(scope="module")
def cookie(h: Harness) -> str:
    h.create_user(address := email(), "teacher")
    return h.login(address)


@pytest.mark.parametrize(("kind", "options", "key", "ok"), CASES)
def test_a_key_that_is_no_choice_blocks_publishing(
    h: Harness, cookie: str, kind: str, options: list[str], key: str, ok: bool
) -> None:
    tid = create(h, cookie)
    assert structure(h, cookie, tid, [question(kind, options) | {"answers": [key]}]).status == 200
    assert blockers(h, cookie, tid) == ([] if ok else ["answer_not_option"])
    assert h.call(cookie, "POST", f"/api/tests/{tid}/publish").status == (200 if ok else 409)


@pytest.mark.parametrize(("kind", "options", "key", "ok"), CASES)
def test_a_correction_that_is_no_choice_is_refused(
    h: Harness, kind: str, options: list[str], key: str, ok: bool
) -> None:
    first = {"multiple_choice": "A", "multiple_choice_multi": "A, B", "tfng": "FALSE", "ynng": "NO"}[kind]
    teacher, tid, _ = typed_test(h, email(), [question(kind, options)], [{"number": 1, "answers": [first]}])
    res = correct(h, teacher, tid, 1, key)
    assert (res.status, res.json.get("error")) == ((200, None) if ok else (409, "answer_not_option"))


def test_an_imported_key_that_is_no_choice_is_flagged(h: Harness, cookie: str) -> None:
    kinds = ["multiple_choice"] * 2 + ["multiple_choice_multi"] * 2 + ["tfng"] * 2
    qs = [question(k, [] if k == "tfng" else COLOURS, n) for n, k in enumerate(kinds, 1)]
    tid = create(h, cookie)
    assert structure(h, cookie, tid, qs).status == 200
    t = {"a": cookie}
    put_key(h, t, tid, make_pdf(1, text="1. F 2. D 3. A, F 4. A, C 5. NG 6. FALSE"))
    assert post(h, t, tid, "import").json["flagged"] == 3
    items = h.call(cookie, "GET", f"/api/tests/{tid}/key").json["items"]
    assert [i["number"] for i in items if i["flagged"]] == [1, 3, 5]


@pytest.mark.parametrize("kind", ["multiple_choice", "multiple_choice_multi"])
def test_a_letter_is_accepted_when_the_options_are_only_on_paper(kind: str) -> None:
    assert pickable(kind, [], ["F"])
    assert decide(KeyDraft(1, ["F"], False, None, None), {1: (kind, None, [])}, None) == "fill"


def test_a_pdf_test_without_stored_options_is_still_published(h: Harness) -> None:
    h.create_user(address := email(), "teacher")
    [user] = h.owner_rows("select id from users where email = %s", (address,))
    t = {"a": h.login(address), "id": user["id"]}
    tid = make(h, t)
    parts = ranges()  # 13 questions, made TRUE/FALSE here, then 13 written ones and 14 multiple choice
    for part in parts[0]["ranges"]:
        part["questionType"] = "tfng"
    assert h.call(t["a"], "PUT", f"/api/tests/{tid}/structure", {"sections": parts}).status == 200
    items = [
        {"number": n, "answers": ["TRUE" if n <= 13 else "rain" if n <= 26 else "F"]} for n in range(1, 41)
    ]
    assert h.call(t["a"], "PUT", f"/api/tests/{tid}/key/items", {"items": items}).status == 200
    assert h.call(t["a"], "POST", f"/api/tests/{tid}/key/review", {"items": items}).status == 200
    assert blockers(h, t["a"], tid) == []
    bad = [{"number": 1, "answers": ["TREU"]}]
    assert h.call(t["a"], "PUT", f"/api/tests/{tid}/key/items", {"items": bad}).status == 200
    assert "answer_not_option" in blockers(h, t["a"], tid)


def test_choose_two_needs_an_option_in_each_box(h: Harness, cookie: str) -> None:
    """Two questions graded together, in either order. Each box holds one letter, or both."""
    pair = [question("multiple_choice", COLOURS, n) | {"answerGroup": 1} for n in (1, 2)]
    for keys, ok in (
        ((["A"], ["C"]), True),
        ((["A", "C"], ["A", "C"]), True),
        ((["A"], ["F"]), False),
        ((["A, C"], ["A, C"]), False),
    ):
        tid = create(h, cookie)
        sent = [q | {"answers": k} for q, k in zip(pair, keys, strict=True)]
        assert structure(h, cookie, tid, sent).status == 200
        assert blockers(h, cookie, tid) == ([] if ok else ["answer_not_option"])


def test_a_published_test_with_such_a_key_is_repaired_by_a_correction(h: Harness) -> None:
    qs = [question("multiple_choice", COLOURS, n) for n in (1, 2)]
    teacher, tid, _ = typed_test(h, email(), qs, [{"number": n, "answers": ["B"]} for n in (1, 2)])
    # As published before the key was checked against the options: B is none of them.
    h.owner_rows("update questions set options = %s where test_id = %s", (COLOURS[:1], tid))
    asg, [student] = assign(h, teacher, tid)
    attempt = submit(h, student, asg, {1: "A", 2: "A"})
    assert result(h, student.cookie, attempt)["correct"] == 0
    assert correct(h, teacher, tid, 1, "red").json["error"] == "answer_not_option"
    assert correct(h, teacher, tid, 1, "A").json["scoreChanged"] == 1  # question 2 may still be wrong
    assert result(h, student.cookie, attempt)["correct"] == 1


PINK = ["pink", *COLOURS[1:]]
MULTI, SINGLE = "multiple_choice_multi", "multiple_choice"
ROMAN = ["i. red", "ii. blue"]


@pytest.mark.parametrize(
    ("kind", "key", "saves", "reviewed"),
    [
        # Nothing in the key was an option yet, so it did not mean another one.
        (SINGLE, "C", [COLOURS[:2], COLOURS[:3]], True),
        (SINGLE, "D", [COLOURS[:2], COLOURS[:3], COLOURS], True),
        (MULTI, "C, D", [COLOURS[:2], COLOURS], True),
        ("matching_headings", "iii", [ROMAN, [*ROMAN, "iii. green"]], True),
        # Part of the key was an option, and options changed.
        (MULTI, "C, D", [COLOURS[:2], COLOURS[:3], COLOURS], False),  # C was one by the last save
        (MULTI, "A, E", [COLOURS, PINK, [*PINK, "white"]], False),
        (MULTI, "A, E", [COLOURS, [*PINK, "white"]], False),
        (MULTI, "A, E", [COLOURS, [*COLOURS, "white"]], False),
        (SINGLE, "B", [COLOURS[:2], COLOURS[:3]], False),
        (SINGLE, "A", [COLOURS, PINK], False),
        (SINGLE, "A", [COLOURS, COLOURS[::-1]], False),
        (SINGLE, "D", [COLOURS, COLOURS[1:], [*COLOURS[1:], "white"]], False),
        (MULTI, "A, C", [COLOURS, COLOURS[::-1]], False),
        (MULTI, "A, D", [COLOURS, COLOURS[1:], [*COLOURS[1:], "white"]], False),
        ("matching_headings", "ii", [ROMAN, ["i. blue", "ii. red"]], False),
        ("matching_headings", "ii", [ROMAN, ROMAN[:1], ["i. red", "ii. green"]], False),
        # Words, not letters typed ahead.
        (MULTI, "feed", [COLOURS[:3], [*COLOURS, "white", "feed"]], False),
        # The list was only on paper, or its values are fixed.
        (SINGLE, "B", [[], COLOURS], False),
        ("tfng", "TREU", [[], ["TREU", "FALSE"]], False),
        ("tfng", "TRUE", [["A. TRUE", "B. FALSE"], ["A. FALSE", "B. TRUE"]], False),
    ],
)
def test_changed_options_keep_a_review_only_when_no_part_of_the_key_was_an_option(
    h: Harness, cookie: str, kind: str, key: str, saves: list[list[str]], reviewed: bool
) -> None:
    """The key is typed and reviewed in step 3; the options change on later visits."""
    tid = create(h, cookie)
    [saved] = structure(h, cookie, tid, [question(kind, saves[0])]).json["sections"][0]["questions"]
    items = {"items": [{"number": 1, "answers": [key]}]}
    assert h.call(cookie, "PUT", f"/api/tests/{tid}/key/items", items).status == 200
    assert h.call(cookie, "POST", f"/api/tests/{tid}/key/review", items).status == 200
    for options in saves[1:]:
        later = question(kind, options) | {"id": saved["id"], "answers": [key], "answerFrom": "stored"}
        assert structure(h, cookie, tid, [later]).status == 200
    assert ("unreviewed_answer" not in blockers(h, cookie, tid)) is reviewed
    assert (h.call(cookie, "POST", f"/api/tests/{tid}/publish").status == 200) is reviewed


@pytest.mark.parametrize(("kind", "key"), [(SINGLE, "F"), (MULTI, "E, F"), ("tfng", "TREU")])
def test_another_type_always_needs_a_review_again(h: Harness, cookie: str, kind: str, key: str) -> None:
    tid = create(h, cookie)
    q = question(kind, [] if kind == "tfng" else COLOURS) | {"answers": [key]}
    [saved] = structure(h, cookie, tid, [q]).json["sections"][0]["questions"]
    later = question("short_answer", []) | {"id": saved["id"], "answers": [key], "answerFrom": "stored"}
    assert structure(h, cookie, tid, [later]).status == 200
    assert blockers(h, cookie, tid) == ["unreviewed_answer"]


def test_a_key_is_refused_exactly_when_no_choice_is_right() -> None:
    rng = random.Random(217)  # noqa: S311  # test data
    kinds = ["multiple_choice", "multiple_choice_multi", "tfng", "ynng"]
    texts = [*"ABCDEFabf", "B.", "(A)", "A, C", "c a", "AD", "A, F", "1", "red", "T", "f", "Y", "n", "NG"]
    texts += ["TRUE", "false.", "Yes", "NO", "Not  Given", "TREU"]
    seen = {True: 0, False: 0}
    for _ in range(20_000):
        kind = rng.choice(kinds)
        options = COLOURS[: rng.randint(1, 4)] if kind.startswith("multiple") else []
        key = tuple(rng.sample(texts, rng.choice((1, 1, 2))))
        picks = choices(kind, options)
        if kind == "multiple_choice_multi":  # what the checkboxes send
            picks = [", ".join(c) for n in range(1, len(picks) + 1) for c in itertools.combinations(picks, n)]
        q = GradableQuestion(1, kind, None, None, key, tuple(options))
        right = any(grade([q], {1: p}, "standard-1")[0].correct for p in picks)
        assert pickable(kind, options, key) is right, (kind, options, key)
        seen[right] += 1
    assert min(seen.values()) > 1000
