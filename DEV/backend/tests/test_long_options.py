"""An option can be 300 characters, so an answer and a key must be able to hold it (#212)."""

from typing import Any

from test_attempts import answers, enter, item, save, submit_with
from test_explain_db import assign, typed_test
from test_matching_labels import correct, email, questions, result

from conftest import Harness

# As long as an option may be, in letters of one, two, three and four bytes.
LONG = [f"{label} {letter * 298}" for label, letter in zip("abcd", "xéệ😀", strict=True)]


def test_the_longest_options_are_saved_and_graded(h: Harness) -> None:
    kinds = ["matching_headings", "summary_completion", "sentence_endings", "matching_features"]
    key = [{"number": n, "answers": [LONG[n - 1]]} for n in range(1, 5)]
    cookie, tid, _ = typed_test(h, email(), questions(LONG, kinds), key)
    asg, [student] = assign(h, cookie, tid)
    with h.later(hours=2):
        attempt, token = enter(h, student, asg)
        picks = [item(1, LONG[0], 1), item(2, LONG[1], 1), item(3, LONG[2], 1), item(4, LONG[0], 1)]
        assert save(h, student, attempt, token, *picks).status == 200
        assert answers(h, student, attempt)[2]["value"] == LONG[1]
        assert submit_with(h, student, attempt, token).status == 200
    marks = result(h, student.cookie, attempt)["items"]
    assert [i["correct"] for i in marks] == [True, True, True, False]
    # A correction can name the whole option too, and the attempt is graded again with it.
    done = correct(h, cookie, tid, 4, LONG[0])
    assert (done.status, done.json["scoreChanged"]) == (200, 1)


def test_the_longest_option_is_kept_when_it_comes_late(h: Harness) -> None:
    key = [{"number": 1, "answers": [LONG[3]]}]
    cookie, tid, _ = typed_test(h, email(), questions(LONG, ["matching_headings"]), key)
    asg, [student] = assign(h, cookie, tid)
    with h.later(hours=2):
        attempt, token = enter(h, student, asg)
    with h.later(hours=20):
        res = save(h, student, attempt, token, item(1, LONG[3], 1))
        assert (res.status, res.json["late"]) == (200, [1])
        detail: Any = h.call(cookie, "GET", f"/api/assignments/{asg}").json
    assert detail["students"][0]["late"] == [{"number": 1, "value": LONG[3]}]


def test_a_full_batch_of_the_longest_answers_fits_in_one_request(h: Harness) -> None:
    key = [{"number": n, "answers": ["A"]} for n in range(1, 41)]
    cookie, tid, _ = typed_test(h, email(), questions(["A one", "B two"], ["matching_headings"] * 40), key)
    asg, [student] = assign(h, cookie, tid)
    with h.later(hours=2):
        attempt, token = enter(h, student, asg)
        res = save(h, student, attempt, token, *(item(n, LONG[3], 1) for n in range(1, 41)))
        assert (res.status, len(res.json["accepted"])) == (200, 40)
