"""A matching option carries its label ("iv. Text") while the key is often the label alone (#208)."""

from typing import Any
from uuid import uuid4

import pytest
from fakes import make_pdf
from test_ai_gate import data
from test_explain_db import assign, typed_test
from test_explain_review import explain, review, submit
from test_key_import import post, put_key
from test_manual_tests import blockers, create, structure

from conftest import Harness, Result
from npa_api import cli
from npa_api.shared.domain import answers
from npa_api.shared.domain.answers import RuleSet, canonical, pickable
from npa_api.tutoring.domain.explanations import Item, parse_reply

ROMAN = ["i. A late start", "ii. Losing the way", "iii. A new idea", "iv. Problems with keeping time"]
LETTER = ["A Ada", "B Ben", "C Cy", "D Dee"]
BARE = ["Late start", "Losing the way", "A new idea", "Problems with keeping time"]
STYLES = {
    "matching_headings": (ROMAN, "iv", "i"),
    "matching_information": ([o.replace(". ", ") ") for o in ROMAN], "iv", "ii"),
    "matching_features": (LETTER, "D", "a"),
    "sentence_endings": ([f"{o[0]}. {o[2:]}" for o in LETTER], "D", "B"),
}


def questions(options: list[str], kinds: list[str]) -> list[dict[str, Any]]:
    return [
        {"number": n, "questionType": kind, "prompt": f"Match {n}", "options": options}
        for n, kind in enumerate(kinds, 1)
    ]


def email() -> str:
    return f"ml-{uuid4().hex[:8]}@test.local"


def published(h: Harness, options: list[str], *accepted: list[str]) -> tuple[str, str]:
    key = [{"number": n, "answers": a} for n, a in enumerate(accepted, 1)]
    cookie, tid, _ = typed_test(h, email(), questions(options, ["matching_headings"] * len(key)), key)
    return cookie, tid


def correct(h: Harness, cookie: str, tid: str, number: int, *accepted: str) -> Result:
    body = {"baseVersion": 1, "items": [{"number": number, "answers": accepted}]}
    with h.later(hours=4):
        return h.call(cookie, "POST", f"/api/tests/{tid}/key/corrections", body)


def result(h: Harness, cookie: str, attempt: str) -> Any:
    with h.later(hours=5):
        return h.call(cookie, "GET", f"/api/attempts/{attempt}/result").json


@pytest.mark.parametrize("kind", STYLES)
def test_a_right_pick_is_right_when_the_key_is_the_label(h: Harness, kind: str) -> None:
    options, right, other = STYLES[kind]
    key = [{"number": 1, "answers": [right]}, {"number": 2, "answers": [other]}]
    cookie, tid, _ = typed_test(h, email(), questions(options, [kind] * 2), key)
    asg, [student] = assign(h, cookie, tid)
    attempt = submit(h, student, asg, {1: options[3], 2: options[2]})  # what the list in the room sends
    assert [i["correct"] for i in result(h, student.cookie, attempt)["items"]] == [True, False]


def test_every_reader_agrees_with_the_mark(
    h: Harness, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cookie, tid = published(h, ROMAN, ["iv"])
    asg, [right, wrong] = assign(h, cookie, tid, students=2)
    explain(h, tid, 1, "WHY", {"i. a late start": "NOT-I"})  # the form that is stored today
    attempts = [submit(h, right, asg, {1: ROMAN[3]}), submit(h, wrong, asg, {1: ROMAN[0]})]

    [a], [b] = (review(h, s, x)["items"] for s, x in zip((right, wrong), attempts, strict=True))
    assert (a["correct"], [c["mark"] for c in a["choices"]]) == (True, [None, None, None, "key"])
    assert (b["correct"], [c["mark"] for c in b["choices"]]) == (False, ["wrong", None, None, "key"])
    assert (a["explanation"]["chosen"], b["explanation"]["chosen"]) == (None, "NOT-I")

    with h.later(hours=3):
        [q] = h.call(cookie, "GET", f"/api/assignments/{asg}/stats").json["questions"]
    assert [(c["isKey"], c["count"]) for c in q["choices"]] == [(False, 1), (False, 0), (False, 0), (True, 1)]

    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setattr(cli, "AI_GATE_DIR", tmp_path)
    monkeypatch.setattr("sys.argv", ["npa-ai-gate", tid])
    cli.ai_gate_command()
    [on_page] = data((tmp_path / f"{tid}.html").read_text(encoding="utf-8"))["questions"]
    assert [(c["key"], c["reason"]) for c in on_page["choices"]] == [
        (False, "NOT-I"),
        (False, None),
        (False, None),
        (True, None),
    ]


@pytest.mark.parametrize("rules", ["standard-1", "pilot-1"])
@pytest.mark.parametrize(
    ("options", "key", "given", "same"),
    [
        (ROMAN, "IV", ROMAN[3], True),
        (ROMAN, "(iv)", ROMAN[3], True),
        (ROMAN, ROMAN[3], ROMAN[3], True),
        (ROMAN, "i", ROMAN[1], False),
        (ROMAN, "ii", ROMAN[0], False),
        (["(i) One", "(ii) Two"], "ii", "(ii) Two", True),
        (["i - One", "ii – Two"], "ii", "ii – Two", True),
        (["i.One", "ii.Two"], "ii", "ii.Two", True),
        (["i", "ii", "iii"], "ii", "ii", True),
        (["i", "ii", "iii"], "i", "ii", False),
        (["A)", "B)"], "B", "B)", True),
        # Words that look like a label, in a list without labels.
        (["A new idea", "Losing the way"], "A", "A new idea", False),
        (["Losing the way", "A new idea"], "A", "A new idea", False),
        (["I was late", "You were late"], "I", "I was late", False),
        (["J. Smith", "A. Brown", "B. Cole"], "A", "A. Brown", False),
        (["B. Brown", "C. Cole"], "B", "B. Brown", False),  # B is also the second in the list
        (["A new idea"], "A", "A new idea", False),
        # A label that is missing or printed twice.
        (["i. One", "Two", "iii. Three"], "i", "i. One", False),
        (["i. One", "i. Two"], "i", "i. One", False),
        # No label at all: a place in the list is never guessed.
        (BARE, "iv", BARE[3], False),
        (BARE, "D", BARE[3], False),
    ],
)
def test_when_a_pick_and_a_key_are_the_same(
    options: list[str], key: str, given: str, same: bool, rules: RuleSet
) -> None:
    pick, right = (canonical("matching_headings", text, rules, options) for text in (given, key))
    assert (pick == right) is same


@pytest.mark.parametrize("kind", ["summary_completion", "short_answer", "tfng", "multiple_choice"])
def test_labels_are_read_in_matching_questions_only(kind: str) -> None:
    assert canonical(kind, "iv", "standard-1", ROMAN) == "iv"


def test_a_key_that_no_option_matches_blocks_publishing(h: Harness) -> None:
    h.create_user(address := email(), "teacher")
    cookie = h.login(address)
    tid = create(h, cookie)
    [q] = questions(BARE, ["matching_headings"])
    assert structure(h, cookie, tid, [q | {"answers": ["iv"]}]).status == 200
    assert blockers(h, cookie, tid) == ["answer_not_option"]
    assert h.call(cookie, "POST", f"/api/tests/{tid}/publish").status == 409
    for ready in ({"answers": [BARE[3]]}, {"options": ROMAN, "answers": ["iv"]}):
        assert structure(h, cookie, tid, [q | ready]).status == 200
        assert blockers(h, cookie, tid) == []


def test_only_matching_questions_with_options_need_an_option_for_the_key() -> None:
    assert pickable("matching_headings", [], ["iv"])  # a PDF test: the options are on paper
    assert pickable("summary_completion", ["fish"], ["rain"])
    assert pickable("matching_headings", ROMAN, ["xx", "iv"])
    assert not pickable("matching_headings", ROMAN, ["xx"])


def test_an_imported_key_that_no_option_matches_is_flagged(h: Harness) -> None:
    h.create_user(address := email(), "teacher")
    t = {"a": h.login(address)}
    tid = create(h, t["a"])
    kinds = ["matching_headings"] * 2
    qs = [q | {"options": o} for q, o in zip(questions([], kinds), (BARE, ROMAN), strict=True)]
    assert structure(h, t["a"], tid, qs).status == 200
    put_key(h, t, tid, make_pdf(1, text="1. iv 2. iv"))
    assert post(h, t, tid, "import").json["flagged"] == 1
    items = h.call(t["a"], "GET", f"/api/tests/{tid}/key").json["items"]
    assert [(i["number"], i["flagged"]) for i in items] == [(1, True), (2, False)]


def test_a_correction_that_no_option_matches_is_refused(h: Harness) -> None:
    cookie, tid = published(h, ROMAN, ["iv"], ["i"])
    refused = correct(h, cookie, tid, 1, "x")
    assert (refused.status, refused.json["error"]) == (409, "answer_not_option")
    assert h.call(cookie, "GET", f"/api/tests/{tid}/key").json["version"] == 1
    assert correct(h, cookie, tid, 1, "iii").status == 200


def test_attempts_graded_wrong_before_are_right_after_any_correction(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    cookie, tid = published(h, ROMAN, ["iv"], ["i"])
    asg, [student] = assign(h, cookie, tid)
    with monkeypatch.context() as old:  # the rule before #208 did not know labels
        old.setattr(answers, "_labelled", lambda _: {})
        attempt = submit(h, student, asg, {1: ROMAN[3], 2: ROMAN[0]})
    assert result(h, student.cookie, attempt)["correct"] == 0  # reading never grades again

    done = correct(h, cookie, tid, 1, "IV")  # the same answer in capitals is a change
    assert (done.status, done.json["regraded"], done.json["scoreChanged"]) == (200, 1, 1)
    after = result(h, student.cookie, attempt)
    assert (after["correct"], after["total"], "scoreUpdatedAt" in after) == (2, 2, True)


def test_the_ai_reason_is_kept_for_a_label_but_never_for_the_key() -> None:
    q = Item(uuid4(), 1, "matching_headings", "Match", ROMAN, ["iv"], "Passage.")
    wrong = [{"answer": a, "reason": a} for a in ("i", ROMAN[1], "iv", ROMAN[3])]
    [out] = parse_reply([q], {"items": [{"number": 1, "correct": "ok", "options": wrong}]})
    assert out.options == {"i. a late start": "i", "ii. losing the way": ROMAN[1]}


def test_a_published_test_without_labels_is_repaired_with_the_full_text(h: Harness) -> None:
    cookie, tid = published(h, ROMAN, ["iv"], ["i"])
    # As a test published before the key was checked against the options.
    h.owner_rows("update questions set options = %s where test_id = %s", (BARE, tid))
    asg, [student] = assign(h, cookie, tid)
    attempt = submit(h, student, asg, {1: BARE[3], 2: BARE[0]})
    assert result(h, student.cookie, attempt)["correct"] == 0  # not guessed from the place in the list
    assert correct(h, cookie, tid, 1, "IV").json["error"] == "answer_not_option"
    assert correct(h, cookie, tid, 1, BARE[3]).json["scoreChanged"] == 1  # question 2 may still be wrong
    assert result(h, student.cookie, attempt)["correct"] == 1
