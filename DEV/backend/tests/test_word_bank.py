"""A box of words is picked from a list, like matching options, while its key is often a letter (#215)."""

import itertools
import random
from typing import Any
from uuid import uuid4

import pytest
from fakes import make_pdf
from test_ai_gate import data
from test_explain_db import assign, typed_test
from test_explain_review import explain, review, submit
from test_key_import import post, put_key
from test_manual_tests import blockers, create, structure
from test_matching_labels import correct, email, questions, result

from conftest import Harness
from npa_api import cli
from npa_api.authoring.domain.key_import import KeyDraft, decide
from npa_api.grading.domain.rules import GradableQuestion, grade
from npa_api.shared.domain import answers
from npa_api.shared.domain.answers import RuleSet, canonical, choices, marked_choices, normalize, pickable
from npa_api.shared.domain.question_types import QUESTION_TYPES
from npa_api.tutoring.domain.explanations import Item, parse_reply

BOX = ["A fish", "B rain", "C deep sea", "D the river"]
BARE = ["fish", "rain", "deep sea", "the river"]
# Every type the room shows as a list as soon as it has options. Multiple choice sends a letter.
LISTED = [t for t in QUESTION_TYPES if not t.startswith("multiple_choice")]
RULES: tuple[RuleSet, ...] = ("standard-1", "pilot-1")


def right(
    kind: str,
    options: list[str],
    key: str,
    given: str,
    rules: RuleSet = "standard-1",
    limit: int | None = None,
) -> bool:
    question = GradableQuestion(1, kind, limit, None, (key,), tuple(options))
    return grade([question], {1: given}, rules)[0].correct


def taken(h: Harness, kind: str, options: list[str], keys: list[str], picks: list[str]) -> Any:
    """Publish, assign, submit, and read the marks."""
    qs = questions(options, [kind] * len(keys))
    if kind.endswith("_completion"):
        qs = [q | {"wordLimit": 1} for q in qs]
    key = [{"number": n, "answers": [k]} for n, k in enumerate(keys, 1)]
    cookie, tid, _ = typed_test(h, email(), qs, key)
    asg, [student] = assign(h, cookie, tid)
    attempt = submit(h, student, asg, dict(enumerate(picks, 1)))
    return [i["correct"] for i in result(h, student.cookie, attempt)["items"]]


@pytest.mark.parametrize("kind", [t for t in LISTED if t not in ("tfng", "ynng")])
def test_a_right_pick_from_a_labelled_list_is_right_for_every_type(h: Harness, kind: str) -> None:
    keys = ["A", "b", "C deep sea", "deep sea", "D", "A"]
    picks = [BOX[0], BOX[1], BOX[2], BOX[2], BOX[3], BOX[1]]
    assert taken(h, kind, BOX, keys, picks) == [True] * 5 + [False]


def test_a_right_true_false_pick_from_a_list_is_right(h: Harness) -> None:
    options = ["A. TRUE", "B. FALSE", "C. NOT GIVEN"]
    picks = [options[0], options[1], options[2], options[1]]
    assert taken(h, "tfng", options, ["TRUE", "F", "C", "TRUE"], picks) == [True, True, True, False]
    assert right("tfng", ["T", "F", "NG"], "NOT GIVEN", "NG")
    assert not pickable("tfng", ["A", "B", "C"], ["TRUE"])
    assert choices("tfng", ["A", "B", "C"]) == ["A", "B", "C"]
    assert choices("tfng", []) == ["TRUE", "FALSE", "NOT GIVEN"]


@pytest.mark.parametrize("kind", LISTED)
@pytest.mark.parametrize("rules", RULES)
def test_a_key_names_exactly_one_option_of_a_labelled_list(kind: str, rules: RuleSet) -> None:
    keys = [(k, n) for n, (label, o) in enumerate(zip("ABCD", BOX, strict=True)) for k in (label, o, BARE[n])]
    for (key, n), limit in itertools.product(keys, (None, 1)):
        assert [right(kind, BOX, key, o, rules, limit) for o in BOX] == [i == n for i in range(4)], key


@pytest.mark.parametrize("rules", RULES)
@pytest.mark.parametrize(
    ("options", "key", "chosen"),
    [
        (BARE, "A", None),  # a place in the list is never guessed
        (["a", "I", "the"], "a", "a"),
        (["a", "I", "the"], "I", "I"),
        (["a", "I", "the"], "B", None),
        (["the", "I", "a"], "A", "a"),
        (["a fish", "rain"], "A", None),
        (["I", "ill", "in"], "i", "I"),
        (["A fish", "B fish", "C rain"], "fish", None),  # two options have the word
        (["A fish", "B fish", "C rain"], "B", "B fish"),
        (["A b", "B a"], "A", "A b"),  # in a labelled list a letter is the label
        (["A -5 degrees", "B 5 degrees"], "5 degrees", "B 5 degrees"),
        (["A – fish", "B – rain"], "rain", "B – rain"),
        (["(A) fish", "(B) rain"], "rain", "(B) rain"),
        (["A. fish", "B. A. fish"], "A. fish", "A. fish"),  # a whole option before another one's word
        (["A)", "B)"], ")", None),
    ],
)
def test_which_option_a_key_names(options: list[str], key: str, chosen: str | None, rules: RuleSet) -> None:
    found = [o for o in options if right("summary_completion", options, key, o, rules)]
    assert found == ([] if chosen is None else [chosen])
    assert pickable("summary_completion", options, [key]) is (chosen is not None)


@pytest.mark.parametrize("kind", ["multiple_choice", "multiple_choice_multi"])
def test_multiple_choice_letters_are_places_and_never_labels(kind: str) -> None:
    assert canonical(kind, "A", "standard-1", BOX) == "a"
    assert pickable(kind, BOX, ["A"])


def test_written_answers_without_options_are_unchanged() -> None:
    def mark(key: str, given: str, rules: RuleSet, limit: int | None = 1) -> str:
        q = GradableQuestion(1, "summary_completion", limit, None, (key,))
        return grade([q], {1: given}, rules)[0].reason

    assert mark("A", "A fish", "standard-1", None) == "wrong"
    assert mark("fish", "A fish", "standard-1") == "over_word_limit"
    assert mark("fish", "a fish", "pilot-1", 2) == "correct"
    assert mark("fish", "a fish", "standard-1", 2) == "wrong"
    assert pickable("summary_completion", [], ["A"])


def test_every_reader_agrees_with_the_mark(
    h: Harness, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    qs = [q | {"wordLimit": 1} for q in questions(BOX, ["summary_completion"])]
    cookie, tid, _ = typed_test(h, email(), qs, [{"number": 1, "answers": ["A"]}])
    asg, [good, bad] = assign(h, cookie, tid, students=2)
    explain(h, tid, 1, "WHY", {"b rain": "NOT-B"})
    attempts = [submit(h, good, asg, {1: BOX[0]}), submit(h, bad, asg, {1: BOX[1]})]

    [a], [b] = (review(h, s, x)["items"] for s, x in zip((good, bad), attempts, strict=True))
    assert (a["correct"], [c["mark"] for c in a["choices"]]) == (True, ["key", None, None, None])
    assert (b["correct"], [c["mark"] for c in b["choices"]]) == (False, ["key", "wrong", None, None])
    assert (a["explanation"]["chosen"], b["explanation"]["chosen"]) == (None, "NOT-B")

    with h.later(hours=3):
        [q] = h.call(cookie, "GET", f"/api/assignments/{asg}/stats").json["questions"]
    assert [(c["isKey"], c["count"]) for c in q["choices"]] == [(True, 1), (False, 1), (False, 0), (False, 0)]

    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setattr(cli, "AI_GATE_DIR", tmp_path)
    monkeypatch.setattr("sys.argv", ["npa-ai-gate", tid])
    cli.ai_gate_command()
    [on_page] = data((tmp_path / f"{tid}.html").read_text(encoding="utf-8"))["questions"]
    assert [(c["key"], c["reason"]) for c in on_page["choices"]] == [
        (True, None),
        (False, "NOT-B"),
        (False, None),
        (False, None),
    ]


def test_the_ai_reason_is_never_kept_for_the_key_of_a_word_bank() -> None:
    q = Item(uuid4(), 1, "summary_completion", "Gap", BOX, ["A"], "Passage.")
    wrong = [{"answer": a, "reason": a} for a in ("A", "fish", BOX[0], "B", BOX[2])]
    [out] = parse_reply([q], {"items": [{"number": 1, "correct": "ok", "options": wrong}]})
    assert out.options == {"b rain": "B", "c deep sea": BOX[2]}


def test_a_letter_that_is_no_option_of_a_word_bank_blocks_publishing(h: Harness) -> None:
    h.create_user(address := email(), "teacher")
    cookie = h.login(address)
    tid = create(h, cookie)
    [q] = questions(BARE, ["summary_completion"])
    assert structure(h, cookie, tid, [q | {"answers": ["A"]}]).status == 200
    assert blockers(h, cookie, tid) == ["answer_not_option"]
    assert h.call(cookie, "POST", f"/api/tests/{tid}/publish").status == 409
    for options, answer in ((BARE, "fish"), (BOX, "A"), ([], "A")):
        ready = q | {"options": options, "answers": [answer], "answerFrom": "typing"}
        assert structure(h, cookie, tid, [ready]).status == 200
        assert blockers(h, cookie, tid) == []


def test_an_imported_letter_that_is_no_option_of_a_word_bank_is_flagged(h: Harness) -> None:
    h.create_user(address := email(), "teacher")
    t = {"a": h.login(address)}
    tid = create(h, t["a"])
    gaps = questions([], ["summary_completion"] * 2)
    qs = [q | {"options": o} for q, o in zip(gaps, (BARE, BOX), strict=True)]
    assert structure(h, t["a"], tid, qs).status == 200
    put_key(h, t, tid, make_pdf(1, text="1. A 2. A"))
    assert post(h, t, tid, "import").json["flagged"] == 1
    items = h.call(t["a"], "GET", f"/api/tests/{tid}/key").json["items"]
    assert [(i["number"], i["flagged"]) for i in items] == [(1, True), (2, False)]


@pytest.mark.parametrize(("options", "decision"), [(BOX, "fill"), ([], "fill_flagged")])
def test_the_word_limit_of_an_imported_key_is_for_written_answers(options: list[str], decision: str) -> None:
    draft = KeyDraft(1, ["A fish"], False, None, None)
    assert decide(draft, {1: ("summary_completion", 1, options)}, None) == decision


def test_a_correction_that_is_no_option_of_a_word_bank_is_refused_and_regrading_reads_labels(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    qs = questions(BOX, ["summary_completion"] * 2)
    cookie, tid, _ = typed_test(h, email(), qs, [{"number": n, "answers": ["A"]} for n in (1, 2)])
    asg, [student] = assign(h, cookie, tid)
    with monkeypatch.context() as old:  # as graded before #215
        old.setattr(answers, "labelled", lambda _: {})
        attempt = submit(h, student, asg, {1: BOX[0], 2: BOX[1]})
    assert result(h, student.cookie, attempt)["correct"] == 0
    refused = correct(h, cookie, tid, 1, "E")
    assert (refused.status, refused.json["error"]) == (409, "answer_not_option")
    done = correct(h, cookie, tid, 2, "rain")
    assert (done.status, done.json["scoreChanged"]) == (200, 1)
    assert result(h, student.cookie, attempt)["correct"] == 2


def old_right(kind: str, options: list[str], key: str, given: str, rules: RuleSet) -> bool:
    """The rule on main before #215, written out: labels in matching only."""

    def read(text: str) -> str:
        s = normalize(text)
        if kind.startswith(("matching", "sentence_endings")):
            return answers.labelled(options).get(s.strip("()"), s)
        short = {"tfng": {"t": "true", "f": "false"}, "ynng": {"y": "yes", "n": "no"}}.get(kind, {})
        return short.get(s, "not given" if short and rules == "pilot-1" and s == "ng" else s)

    pick, accepted = read(given), read(key)
    bare = next((pick[len(a) :] for a in ("the ", "a ", "an ") if pick.startswith(a)), pick)
    return pick == accepted or (rules == "pilot-1" and bare == accepted)


def test_no_right_answer_becomes_wrong_and_new_right_ones_name_one_option() -> None:
    rng = random.Random(215)  # noqa: S311  # test data
    words = [*BARE, "a", "I", "b", "a fish", "an owl", "owl", "the", "True", "FALSE", "Not Given", "ng", "-5"]
    styles = ("{l} {w}", "{l}. {w}", "({l}) {w}", "{l} – {w}", "{l}", "{w}")
    gained = 0
    for _ in range(20_000):
        kind, rules, size = rng.choice(LISTED), rng.choice(RULES), rng.randint(1, 5)
        style, labels = rng.choice(styles), rng.choice((list("ABCDE"), ["i", "ii", "iii", "iv", "v"]))
        picked = [rng.choice(words) for _ in range(size)]
        options = [style.format(l=label, w=w) for label, w in zip(labels, picked, strict=False)]
        key = rng.choice([*labels, *words, *options])
        old = [old_right(kind, options, key, o, rules) for o in options]
        new = [right(kind, options, key, o, rules) for o in options]
        labelled = bool(answers.labelled(options))
        case = (kind, rules, options, key, old, new)
        if not labelled and "ng" not in {normalize(x) for x in (key, *options)}:
            assert new == old, case
        if labelled:
            assert sum(new) <= 1, case
            # Only the pilot rule took a label for an article: "A fish" was "fish" even beside "B fish".
            assert rules == "pilot-1" or all(n or not o for o, n in zip(old, new, strict=True)), case
        assert any(new) or not pickable(kind, options, [key]), case
        marks = marked_choices(kind, options, [key], None)
        assert marks is not None
        if rules == "standard-1":
            assert [m["mark"] == "key" for m in marks] == new, case
        gained += sum(new) > sum(old)
    assert gained > 1000
