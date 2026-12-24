"""RDG-07: a teacher tags one main cause on a wrong question of a finished attempt. Every text is invented."""

import json
from typing import Any

import pytest
from test_attempt_comments import PENDING, comment, finished, remove, review, texts
from test_key_corrections import World
from test_release_results import keys_of

from conftest import Harness, Result
from npa_api.review.infrastructure.results import PostgresResults

CAUSES = ["vocabulary", "paraphrase", "trap", "grammar", "time", "spelling"]


def tag(
    w: World, attempt: str, number: int | str, cause: Any = "trap", cookie: str | None = None, **later: float
) -> Result:
    with w.h.later(**(later or {"hours": 4})):
        return w.h.call(
            cookie or w.teacher, "PUT", f"/api/attempts/{attempt}/causes/{number}", {"cause": cause}
        )


def untag(w: World, attempt: str, number: int, cookie: str | None = None, **later: float) -> Result:
    with w.h.later(**(later or {"hours": 4})):
        return w.h.call(cookie or w.teacher, "DELETE", f"/api/attempts/{attempt}/causes/{number}")


def causes(body: dict[str, Any]) -> dict[int, str]:
    return {i["number"]: i["cause"] for i in body["items"] if i["cause"] is not None}


def stored(w: World, attempt: str) -> dict[int, str]:
    rows = w.h.owner_rows("select * from attempt_error_causes where attempt_id = %s", (attempt,))
    return {r["question_number"]: r["cause"] for r in rows}


# Teacher


def test_teacher_tags_changes_and_clears_wrong_and_blank_questions(h: Harness) -> None:
    w, attempt = finished(h)
    assert causes(review(w, attempt, None)) == {}
    for cause in CAUSES:  # each one replaces the one before
        res = tag(w, attempt, 2, cause)
        assert (res.status, res.json) == (200, {"number": 2, "cause": cause})
        assert causes(review(w, attempt, None)) == stored(w, attempt) == {2: cause}
    assert tag(w, attempt, 3, "time").status == 200  # a blank answer is a wrong one
    assert (untag(w, attempt, 2).status, untag(w, attempt, 2).status) == (204, 204)
    assert causes(review(w, attempt, None)) == stored(w, attempt) == {3: "time"}


def test_a_right_question_is_refused(h: Harness) -> None:
    w, attempt = finished(h)
    for res in (tag(w, attempt, 1), untag(w, attempt, 1)):
        assert (res.status, res.json["error"]) == (409, "question_correct")
    assert stored(w, attempt) == {}


@pytest.mark.parametrize("cause", ["", "Trap", "careless", None, 5, ["trap", "time"]])
def test_an_unknown_cause_writes_nothing(h: Harness, cause: Any) -> None:
    w, attempt = finished(h)
    assert tag(w, attempt, 2, "trap").status == 200
    res = tag(w, attempt, 2, cause)
    assert (res.status, res.json["error"]) == (400, "invalid_input")
    assert stored(w, attempt) == {2: "trap"}


@pytest.mark.parametrize("number", [0, 4, -1, 99999999999999, "x"])
def test_question_not_in_the_test_is_400(h: Harness, number: int | str) -> None:
    w, attempt = finished(h)
    res = tag(w, attempt, number)
    assert (res.status, res.json["error"]) == (400, "invalid_input")
    assert stored(w, attempt) == {}


def test_open_attempt_is_refused_until_it_is_settled(h: Harness) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "alpha"}, submit=False)
    for res in (tag(w, attempt, 2, hours=2), untag(w, attempt, 2, hours=2)):
        assert (res.status, res.json["error"]) == (409, "attempt_not_final")
    assert stored(w, attempt) == {}
    # Past the deadline nobody has settled it yet: the tag itself does, then saves.
    assert tag(w, attempt, 2, hours=4).status == 200
    assert stored(w, attempt) == {2: "trap"}


def test_cause_and_comment_are_independent(h: Harness) -> None:
    w, attempt = finished(h)
    assert tag(w, attempt, 2).status == 200 and comment(w, attempt, 3, "only words").status == 200
    for who in (None, 0):
        body = review(w, attempt, who)
        assert (causes(body), texts(body)) == ({2: "trap"}, {3: "only words"})
    # A question with a cause alone is not a comment on the result page.
    assert [c["number"] for c in w.result(attempt)["comments"]] == [3]
    assert comment(w, attempt, 2, "both").status == 200 and tag(w, attempt, 3, "time").status == 200
    assert remove(w, attempt, 2).status == 204 and untag(w, attempt, 3).status == 204
    body = review(w, attempt)
    assert (causes(body), texts(body)) == ({2: "trap"}, {3: "only words"})


# Student


@pytest.mark.parametrize(
    ("count", "extra", "later"),
    [
        (2, {}, {"hours": 2}),  # a classmate has not handed in
        (1, {"releasePolicy": "scheduled", "releaseAt": "2026-11-23T05:00:00Z"}, {"hours": 4}),
        (1, {"maxAttempts": 2}, {"hours": 4}),  # one more attempt left
    ],
)
def test_nothing_hints_at_causes_before_release(
    h: Harness, count: int, extra: dict[str, Any], later: dict[str, float]
) -> None:
    w = World(h, count)
    attempt = w.do(w.assign(**extra), {1: "alpha"})
    before = (w.result(attempt, **later), review(w, attempt, **later))
    assert tag(w, attempt, 2, "paraphrase", **later).status == 200
    after = (w.result(attempt, **later), review(w, attempt, **later))
    assert after == before
    for body in after:
        assert set(body) == PENDING
        assert "paraphrase" not in json.dumps(body) and "cause" not in " ".join(keys_of(body)).lower()
    assert causes(review(w, attempt, None, **later)) == {2: "paraphrase"}
    # Once released, the student reads it.
    assert causes(review(w, attempt, hours=30)) == {2: "paraphrase"}


# Regrading


def test_cause_hides_while_the_question_is_right_and_comes_back(h: Harness) -> None:
    w, attempt = finished(h)
    assert tag(w, attempt, 2, "trap").status == 200 and tag(w, attempt, 3, "time").status == 200
    assert comment(w, attempt, 2, "kept").status == 200
    assert w.correct({2: ["nope"]}).status == 200
    for who in (None, 0):
        body = review(w, attempt, who)
        assert body["items"][1]["correct"] is True
        assert (causes(body), texts(body)) == ({3: "time"}, {2: "kept"})  # 3 is still wrong: untouched
    for res in (tag(w, attempt, 2, "grammar"), untag(w, attempt, 2)):
        assert (res.status, res.json["error"]) == (409, "question_correct")
    assert stored(w, attempt) == {2: "trap", 3: "time"}
    assert w.correct({2: ["beta"]}, base=2).status == 200
    for who in (None, 0):
        assert causes(review(w, attempt, who)) == {2: "trap", 3: "time"}


@pytest.mark.parametrize("who", [None, 0])
def test_a_correction_between_the_two_reads_never_puts_a_cause_on_a_right_question(
    h: Harness, monkeypatch: pytest.MonkeyPatch, who: int | None
) -> None:
    w, attempt = finished(h)
    assert tag(w, attempt, 2, "trap").status == 200
    assert w.correct({2: ["nope"]}).status == 200  # right for now, so the cause is hidden
    read = PostgresResults.feedback

    def corrected_first(*args: Any) -> list[dict[str, Any]]:
        assert w.correct({2: ["beta"]}, base=2).status == 200  # wrong again, after the marks were read
        return read(*args)

    with monkeypatch.context() as m:
        m.setattr(PostgresResults, "feedback", corrected_first)
        item = review(w, attempt, who)["items"][1]
    assert (item["correct"], item["cause"]) == (True, None)
    item = review(w, attempt, who)["items"][1]
    assert (item["correct"], item["cause"]) == (False, "trap")


# Isolation


def test_other_teacher_and_students_cannot_read_or_write(h: Harness) -> None:
    w = World(h, 2)
    attempt = w.do(w.assign(), {1: "alpha"})
    assert tag(w, attempt, 2).status == 200
    other = World(h).teacher
    assert (tag(w, attempt, 2, "time", cookie=other).status, untag(w, attempt, 2, other).status) == (404, 404)
    own = w.students[0].cookie
    assert (tag(w, attempt, 2, "time", cookie=own).status, untag(w, attempt, 2, own).status) == (403, 403)
    with h.later(hours=30):
        for cookie in (other, w.students[1].cookie):
            assert h.call(cookie, "GET", f"/api/attempts/{attempt}/review").status == 404
    assert stored(w, attempt) == {2: "trap"}


def test_404_comes_before_any_other_check_and_settles_nothing(h: Harness) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "alpha"}, submit=False)
    other = World(h).teacher
    assert tag(w, attempt, 999, cookie=other).status == 404
    assert h.owner_rows("select status from attempts where id = %s", (attempt,))[0]["status"] == "in_progress"
