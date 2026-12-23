"""RDG-06: a teacher comments on single questions of a finished attempt. Every text is invented."""

import json
from datetime import datetime, timedelta
from typing import Any

import pytest
from test_key_corrections import World
from test_release_results import keys_of

from conftest import Harness, Result

TEXT = "Đọc lại câu này: <b>all</b>\nrồi tìm ngoại lệ."
PENDING = {"released", "status", "expectedAt", "testTitle", "submittedAt"}


def comment(
    w: World, attempt: str, number: int | str, text: Any = TEXT, cookie: str | None = None, **later: float
) -> Result:
    with w.h.later(**(later or {"hours": 4})):
        return w.h.call(
            cookie or w.teacher, "PUT", f"/api/attempts/{attempt}/comments/{number}", {"text": text}
        )


def remove(w: World, attempt: str, number: int, cookie: str | None = None, **later: float) -> Result:
    with w.h.later(**(later or {"hours": 4})):
        return w.h.call(cookie or w.teacher, "DELETE", f"/api/attempts/{attempt}/comments/{number}")


def review(w: World, attempt: str, who: int | None = 0, **later: float) -> dict[str, Any]:
    cookie = w.teacher if who is None else w.students[who].cookie
    with w.h.later(**(later or {"hours": 4})):
        res = w.h.call(cookie, "GET", f"/api/attempts/{attempt}/review")
    assert res.status == 200
    return dict(res.json)


def texts(body: dict[str, Any]) -> dict[int, str]:
    return {i["number"]: i["comment"]["text"] for i in body["items"] if i["comment"] is not None}


def stored(w: World, attempt: str) -> list[dict[str, Any]]:
    return w.h.owner_rows(
        "select * from attempt_comments where attempt_id = %s order by question_number", (attempt,)
    )


def finished(h: Harness) -> tuple[World, str]:
    """One released attempt: question 1 right, 2 wrong, 3 blank."""
    w = World(h)
    return w, w.do(w.assign(), {1: "alpha", 2: "nope"})


# Teacher


def test_teacher_writes_edits_and_deletes_on_right_wrong_and_blank(h: Harness) -> None:
    w, attempt = finished(h)
    for n in (1, 2, 3):
        res = comment(w, attempt, n, f"  note {n}\n")
        assert (res.status, res.json["number"], res.json["comment"]) == (200, n, f"note {n}")
        assert datetime.fromisoformat(res.json["updatedAt"]) == h.now + timedelta(hours=4)
    body = review(w, attempt, None)
    assert texts(body) == {1: "note 1", 2: "note 2", 3: "note 3"}
    assert body["items"][0]["comment"] == {
        "text": "note 1",
        "updatedAt": (h.now + timedelta(hours=4)).isoformat(),
    }
    assert comment(w, attempt, 2, TEXT, hours=5).status == 200
    assert (remove(w, attempt, 1).status, remove(w, attempt, 1).status) == (204, 204)
    body = review(w, attempt, None)
    assert texts(body) == {2: TEXT, 3: "note 3"}
    assert body["items"][1]["comment"]["updatedAt"] == (h.now + timedelta(hours=5)).isoformat()


@pytest.mark.parametrize("text", ["", " \n\t ", "x" * 2001, "a\x00b", None, 5])
def test_bad_text_writes_nothing(h: Harness, text: Any) -> None:
    w, attempt = finished(h)
    assert comment(w, attempt, 1, "kept").status == 200
    res = comment(w, attempt, 1, text)
    assert (res.status, res.json["error"]) == (400, "invalid_input")
    assert [r["body"] for r in stored(w, attempt)] == ["kept"]


def test_2000_characters_are_counted_after_trimming(h: Harness) -> None:
    w, attempt = finished(h)
    assert comment(w, attempt, 1, "  " + "😀" * 2000 + "  ").status == 200
    assert len(texts(review(w, attempt, None))[1]) == 2000


@pytest.mark.parametrize("number", [0, 4, -1, 99999999999999, "x"])
def test_question_not_in_the_test_is_400(h: Harness, number: int | str) -> None:
    w, attempt = finished(h)
    res = comment(w, attempt, number)
    assert (res.status, res.json["error"]) == (400, "invalid_input")
    assert stored(w, attempt) == []


def test_open_attempt_is_refused_until_it_is_settled(h: Harness) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "alpha"}, submit=False)
    for res in (comment(w, attempt, 1, hours=2), remove(w, attempt, 1, hours=2)):
        assert (res.status, res.json["error"]) == (409, "attempt_not_final")
    assert stored(w, attempt) == []
    # Past the deadline nobody has settled it yet: the comment itself does, then saves.
    assert comment(w, attempt, 1, hours=4).status == 200
    assert texts(review(w, attempt, None)) == {1: TEXT}


def test_teacher_sees_the_name_and_the_real_release_status(h: Harness) -> None:
    w = World(h, 2)
    h.owner_rows("update users set display_name = 'An Test' where id = %s", (w.students[0].id,))
    aid = w.assign()
    attempt = w.do(aid, {1: "alpha"})
    body = review(w, attempt, None, hours=2)
    assert body["released"] is False and body["student"] == {"name": "An Test"} and len(body["items"]) == 3
    w.do(aid, {1: "alpha"}, who=1)  # the last student hands in, so the class result is released
    body = review(w, attempt, None, hours=2)
    assert body["released"] is True and body["student"] == {"name": "An Test"}


def test_teacher_opens_an_earlier_attempt(h: Harness) -> None:
    w = World(h)
    aid = w.assign(maxAttempts=2)
    first, second = w.do(aid, {1: "alpha"}), w.do(aid, {2: "beta"})
    assert comment(w, first, 1, "on the first").status == 200
    assert texts(review(w, first, None)) == {1: "on the first"}
    assert texts(review(w, second, None)) == {}


# Student


def test_student_reads_comments_after_release(h: Harness) -> None:
    w, attempt = finished(h)
    empty = w.result(attempt)
    assert empty["comments"] == [] and texts(review(w, attempt)) == {}
    for n in (3, 1):
        assert comment(w, attempt, n, f"note {n}").status == 200
    at = (h.now + timedelta(hours=4)).isoformat()
    assert w.result(attempt)["comments"] == [
        {"number": 1, "text": "note 1", "updatedAt": at},
        {"number": 3, "text": "note 3", "updatedAt": at},
    ]
    assert texts(review(w, attempt)) == {1: "note 1", 3: "note 3"}
    # Changes after release show on the next load.
    assert comment(w, attempt, 1, TEXT).status == 200 and remove(w, attempt, 3).status == 204
    assert texts(review(w, attempt)) == {1: TEXT}
    assert [c["text"] for c in w.result(attempt)["comments"]] == [TEXT]


def test_student_response_gains_only_the_comment(h: Harness) -> None:
    w, attempt = finished(h)
    assert comment(w, attempt, 1).status == 200
    body = review(w, attempt)
    assert set(body) == {"released", "testTitle", "items"} and body["released"] is True
    assert set(body["items"][0]) == {
        "number",
        "type",
        "sectionTitle",
        "prompt",
        "options",
        "choices",
        "answer",
        "correct",
        "key",
        "explanation",
        "explanationState",
        "comment",
        "cause",
    }
    assert set(body["items"][0]["comment"]) == {"text", "updatedAt"}
    result = w.result(attempt)
    assert set(result) == {
        "released",
        "status",
        "attemptNumber",
        "maxAttempts",
        "testTitle",
        "submittedAt",
        "correct",
        "total",
        "percent",
        "isTrial",
        "countsForProgress",
        "sections",
        "items",
        "comments",
    }


@pytest.mark.parametrize(
    ("count", "extra", "later"),
    [
        (2, {}, {"hours": 2}),  # a classmate has not handed in
        (1, {"releasePolicy": "scheduled", "releaseAt": "2026-11-23T05:00:00Z"}, {"hours": 4}),
        (1, {"maxAttempts": 2}, {"hours": 4}),  # one more attempt left
    ],
)
def test_nothing_hints_at_comments_before_release(
    h: Harness, count: int, extra: dict[str, Any], later: dict[str, float]
) -> None:
    w = World(h, count)
    attempt = w.do(w.assign(**extra), {1: "alpha"})
    before = (w.result(attempt, **later), review(w, attempt, **later))
    assert comment(w, attempt, 1, "SECRET", **later).status == 200
    after = (w.result(attempt, **later), review(w, attempt, **later))
    assert after == before
    for body in after:
        assert set(body) == PENDING
        assert "SECRET" not in json.dumps(body) and "comment" not in " ".join(keys_of(body)).lower()
    # The teacher sees it, marked as not released.
    teacher = review(w, attempt, None, **later)
    assert teacher["released"] is False and texts(teacher) == {1: "SECRET"}


# Isolation and regrading


def test_other_teacher_and_other_student_get_404(h: Harness) -> None:
    w = World(h, 2)
    attempt = w.do(w.assign(), {1: "alpha"})
    assert comment(w, attempt, 1).status == 200
    other = World(h).teacher
    assert comment(w, attempt, 1, "hacked", cookie=other).status == 404
    assert remove(w, attempt, 1, cookie=other).status == 404
    with h.later(hours=30):
        for cookie in (other, w.students[1].cookie):
            for path in ("review", "result"):
                assert h.call(cookie, "GET", f"/api/attempts/{attempt}/{path}").status == 404
    assert [r["body"] for r in stored(w, attempt)] == [TEXT]


def test_404_comes_before_any_other_check_and_settles_nothing(h: Harness) -> None:
    w = World(h)
    attempt = w.do(w.assign(), {1: "alpha"}, submit=False)
    other = World(h).teacher
    assert comment(w, attempt, 999, cookie=other).status == 404
    assert h.owner_rows("select status from attempts where id = %s", (attempt,))[0]["status"] == "in_progress"


def test_student_cannot_write(h: Harness) -> None:
    w, attempt = finished(h)
    student = w.students[0].cookie
    assert comment(w, attempt, 1, cookie=student).status == 403
    assert remove(w, attempt, 1, cookie=student).status == 403
    assert stored(w, attempt) == []


def test_s6_comments_survive_a_key_correction(h: Harness) -> None:
    w, attempt = finished(h)
    for n in (1, 2, 3):
        assert comment(w, attempt, n, f"note {n}").status == 200
    rows = stored(w, attempt)
    assert w.correct({1: ["uno"], 2: ["nope"]}).status == 200
    assert len(w.runs(attempt)) == 2 and stored(w, attempt) == rows
    body = review(w, attempt)
    assert [(i["number"], i["correct"]) for i in body["items"]] == [(1, False), (2, True), (3, False)]
    assert texts(body) == {1: "note 1", 2: "note 2", 3: "note 3"}


def test_comment_text_never_reaches_the_audit_log(h: Harness) -> None:
    w, attempt = finished(h)
    assert comment(w, attempt, 1, "PRIVATE-NOTE").status == 200
    assert "PRIVATE-NOTE" not in json.dumps(h.owner_rows("select * from audit_log"), default=str)
