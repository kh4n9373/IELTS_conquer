"""#237: a save of the questions that arrives after a newer one of the same page changes nothing."""

from typing import Any

import pytest
from psycopg import OperationalError

from conftest import Harness, Result
from npa_api.authoring.infrastructure.tests import PostgresTests

Json = dict[str, Any]
PAGE, OTHER_PAGE = 2**53 - 1, 7


@pytest.fixture(scope="module")
def cookie(h: Harness) -> str:
    h.create_user("late-a@test.local", "teacher")
    return h.login("late-a@test.local")


@pytest.fixture
def tid(h: Harness, cookie: str) -> str:
    body = {"title": "Zorbs", "sourceType": "self_authored", "testType": "course",
            "durationMinutes": 60, "authoring": "manual"}  # fmt: skip
    return str(h.call(cookie, "POST", "/api/tests", body).json["id"])


def question(answer: str, **changes: Any) -> Json:
    q = {"id": None, "number": 1, "questionType": "multiple_choice", "prompt": f"Prompt {answer}",
         "options": ["red", "blue", "green"], "answers": [answer], "answerFrom": "typing"}  # fmt: skip
    return q | changes


def put(h: Harness, cookie: str, tid: str, questions: list[Json], save: Json | None) -> Result:
    body: Json = {"sections": [{"title": "Part", "body": "Text", "questions": questions}]}
    return h.call(
        cookie, "PUT", f"/api/tests/{tid}/structure", body | ({} if save is None else {"save": save})
    )


def send(h: Harness, cookie: str, tid: str, answer: str, number: int, page: int = PAGE) -> Json:
    res = put(h, cookie, tid, [question(answer)], {"page": page, "number": number})
    assert res.status == 200, res.json
    return dict(res.json)


def stored(h: Harness, cookie: str, tid: str) -> tuple[Json, list[Json]]:
    return (
        h.call(cookie, "GET", f"/api/tests/{tid}").json,
        h.call(cookie, "GET", f"/api/tests/{tid}/key").json["items"],
    )


def answers(h: Harness, cookie: str, tid: str) -> list[tuple[list[str], bool]]:
    return [(i["answers"], i["reviewed"]) for i in stored(h, cookie, tid)[1]]


def audits(h: Harness, tid: str) -> int:
    rows = h.owner_rows("select 1 from audit_log where entity_id = %s and action = 'test.structure'", (tid,))
    return len(rows)


def test_a_late_save_changes_nothing_and_answers_with_what_is_stored(
    h: Harness, cookie: str, tid: str
) -> None:
    send(h, cookie, tid, "B", 2)
    before = stored(h, cookie, tid)
    assert send(h, cookie, tid, "A", 1)["sections"] == before[0]["sections"]
    assert stored(h, cookie, tid) == before
    assert answers(h, cookie, tid) == [(["B"], True)]
    assert audits(h, tid) == 1
    send(h, cookie, tid, "C", 3)  # the page goes on
    assert answers(h, cookie, tid) == [(["C"], True)]


def test_the_same_save_arriving_twice_is_written_once(h: Harness, cookie: str, tid: str) -> None:
    first = send(h, cookie, tid, "B", 1)
    assert send(h, cookie, tid, "B", 1) == first  # a new question got its id once
    assert audits(h, tid) == 1


def test_a_newer_save_that_failed_does_not_shut_out_the_older_one(h: Harness, cookie: str, tid: str) -> None:
    twice = [question("B"), question("B")]
    assert put(h, cookie, tid, twice, {"page": PAGE, "number": 2}).status == 400
    send(h, cookie, tid, "A", 1)
    assert answers(h, cookie, tid) == [(["A"], True)]
    send(h, cookie, tid, "B", 3)
    assert answers(h, cookie, tid) == [(["B"], True)]


def test_a_save_undone_by_the_database_gives_its_number_back(
    h: Harness, cookie: str, tid: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise OperationalError("connection lost")

    with monkeypatch.context() as broken, pytest.raises(OperationalError):
        broken.setattr(PostgresTests, "replace_structure", fail)
        send(h, cookie, tid, "B", 2)
    send(h, cookie, tid, "A", 1)
    assert answers(h, cookie, tid) == [(["A"], True)]


def test_two_pages_do_not_shut_each_other_out(h: Harness, cookie: str, tid: str) -> None:
    """The last one still wins, also a page opened later that counts from 1. Each keeps its own order."""
    send(h, cookie, tid, "A", 5)
    send(h, cookie, tid, "B", 1, OTHER_PAGE)
    assert answers(h, cookie, tid) == [(["B"], True)]
    send(h, cookie, tid, "C", 4)
    assert answers(h, cookie, tid) == [(["B"], True)]
    send(h, cookie, tid, "C", 6)
    assert answers(h, cookie, tid) == [(["C"], True)]


def test_a_late_save_does_not_undo_a_correction_made_after_the_newer_one(
    h: Harness, cookie: str, tid: str
) -> None:
    send(h, cookie, tid, "B", 2)
    items = {"items": [{"number": 1, "answers": ["C"]}]}
    assert h.call(cookie, "PUT", f"/api/tests/{tid}/key/items", items).status == 200
    send(h, cookie, tid, "A", 1)
    assert answers(h, cookie, tid) == [(["C"], False)]


def test_a_page_that_sends_no_number_is_always_saved(h: Harness, cookie: str, tid: str) -> None:
    send(h, cookie, tid, "B", 9)
    assert put(h, cookie, tid, [question("A")], None).status == 200
    assert answers(h, cookie, tid) == [(["A"], True)]
    send(h, cookie, tid, "C", 8)
    assert answers(h, cookie, tid) == [(["A"], True)]


def test_each_test_counts_alone(h: Harness, cookie: str, tid: str) -> None:
    body = {"title": "Two", "sourceType": "self_authored", "testType": "course",
            "durationMinutes": 60, "authoring": "manual"}  # fmt: skip
    other = str(h.call(cookie, "POST", "/api/tests", body).json["id"])
    send(h, cookie, tid, "A", 2)
    send(h, cookie, other, "B", 1)
    assert answers(h, cookie, other) == [(["B"], True)]


def test_a_late_save_to_a_published_test_or_of_another_teacher_is_refused(
    h: Harness, cookie: str, tid: str
) -> None:
    send(h, cookie, tid, "B", 2)
    h.create_user("late-b@test.local", "teacher")
    save = {"page": PAGE, "number": 1}
    assert put(h, h.login("late-b@test.local"), tid, [question("A")], save).status == 404
    assert h.call(cookie, "POST", f"/api/tests/{tid}/publish").status == 200
    assert put(h, cookie, tid, [question("A")], save).status == 409
    assert answers(h, cookie, tid) == [(["B"], True)]


@pytest.mark.parametrize("save", [{"page": 1}, {"number": 1}, {"page": 1, "number": 0},
                                  {"page": 1, "number": 2**31}, {"page": 2**53, "number": 1},
                                  {"page": -1, "number": 1}, {"page": "1", "number": 1}])  # fmt: skip
def test_a_malformed_save_number_is_refused(h: Harness, cookie: str, tid: str, save: Json) -> None:
    assert put(h, cookie, tid, [question("A")], save).status == 400
