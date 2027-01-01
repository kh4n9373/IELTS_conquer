"""What the draft answer key (Bảng đáp án) API promises: typing, reviewing, importing and scanning answers."""

import logging
import math
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytest
import test_authoring_contract as authoring
from fakes import make_pdf
from fastapi.testclient import TestClient
from test_assignment_contract import answer, error, while_locked
from test_authoring_contract import Json, asset, audit, broken, get, items, job, make, publish, save, steps
from test_files_contract import (  # noqa: F401  # `storage` watches every test here too
    TEST_ROW,
    Storage,
    bare,
    everything,
    lock_held,
    set_status,
    storage,
)
from test_ocr_worker import Clock, FakeProvider

from conftest import Harness, Result
from npa_api.authoring.domain.ocr import OcrLine, OcrPage
from npa_api.worker import run_once

WORDS: Json = {"questionType": "short_answer", "wordLimit": 2, "prompt": "Name it"}
# No question 11: a file may name one that does not exist.
NUMBERS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13]
KINDS: dict[int, Json] = {
    9: {"questionType": "tfng", "prompt": "True?"},
    10: {"questionType": "multiple_choice", "prompt": "Pick", "options": ["red", "blue"]},
}
OLD_BOX = [0.5, 0.5, 0.6, 0.6]
BOX = (0.1, 0.2, 0.3, 0.4)
KEY_ASSET = "select 1 from test_assets where test_id = %(id)s and kind = 'key_source'"
KEY_JOB = """select 1 from ocr_jobs where asset_id =
               (select id from test_assets where test_id = %(id)s and kind = 'key_source')"""

# number: answers, origin, reviewed, flagged
Stored = dict[int, tuple[list[str], str, bool, bool]]


def new_test(h: Harness, cookie: str, numbers: list[int] = NUMBERS) -> str:
    tid = make(h, cookie)
    questions = [KINDS.get(n, WORDS) | {"number": n} for n in numbers]
    assert save(h, cookie, tid, questions).status == 200
    return tid


def add_key(h: Harness, tid: str, stored: Stored, version: int = 1) -> UUID:
    [made] = h.owner_rows(
        """insert into keys.answer_key_versions (test_id, teacher_id, version)
           select id, teacher_id, %s from tests where id = %s returning id, teacher_id""",
        (version, tid),
    )
    for n, (answers, origin, reviewed, flagged) in stored.items():
        h.owner_rows(
            """insert into keys.answer_key_items (version_id, teacher_id, question_number, answers, origin,
                 flagged, note, source_page, source_bbox, reviewed_at, reviewed_by)
               values (%s, %s, %s, %s, %s, %s, 'why', 3, '[0.5, 0.5, 0.6, 0.6]',
                 case when %s then timestamptz '2026-01-01' end, case when %s then %s::uuid end)""",
            (made["id"], made["teacher_id"], n, answers, origin, flagged, reviewed, reviewed,
             made["teacher_id"]),
        )  # fmt: skip
    version_id: UUID = made["id"]
    return version_id


def rows_of(h: Harness, tid: str) -> list[list[Json]]:
    """Everything stored about one test."""
    files = "select id from test_assets where test_id = %s"
    versions = "select id from keys.answer_key_versions where test_id = %s"
    return [
        h.owner_rows(f"select * from {table} where {where} order by 1, 2, 3", (tid,))
        for table, where in [
            ("tests", "id = %s"),
            ("test_assets", "test_id = %s"),
            ("ocr_jobs", f"asset_id in ({files})"),
            ("keys.answer_key_versions", "test_id = %s"),
            ("keys.answer_key_items", f"version_id in ({versions})"),
            ("audit_log", "entity_id = %s"),
        ]
    ]


@pytest.fixture(scope="module")
def me(h: Harness) -> authoring.Teacher:
    teacher = h.create_user("ak-a@test.local", "teacher")
    h.create_user("ak-b@test.local", "teacher")
    cookie = h.login("ak-a@test.local")
    # Another test of the same teacher: more questions, a newer key, and both files being read.
    # No worker can take these jobs: they are running and have no lease that could end.
    other = new_test(h, cookie, list(range(1, 21)))
    add_key(h, other, {n: ([f"other{n}"], "scan", False, False) for n in range(1, 21)}, version=5)
    for kind in ("student_pdf", "key_source"):
        job(h, asset(h, other, kind, approved=True), "running", attempts=1)
    return authoring.Teacher(teacher, cookie, h.login("ak-b@test.local"), other)


@pytest.fixture(autouse=True)
def the_other_test_stays_the_same(h: Harness, me: authoring.Teacher) -> Iterator[None]:
    h.owner_rows("delete from ocr_jobs where state = 'queued'")  # left by the test before, for no worker
    before = rows_of(h, me.other_test)
    yield
    assert rows_of(h, me.other_test) == before


def call(h: Harness, cookie: str, method: str, tid: str, path: str, body: Any = None) -> Result:
    client = TestClient(h.app, raise_server_exceptions=False)
    res = client.request(method, f"/api/tests/{tid}/key{path}", json=body, headers={"cookie": cookie})
    return Result(res.status_code, res.json(), res.headers)


def sent(answers: dict[int, list[str]]) -> Json:
    return {"items": [{"number": n, "answers": a} for n, a in answers.items()]}


def put(h: Harness, me: authoring.Teacher, tid: str, answers: dict[int, list[str]]) -> Result:
    return call(h, me.cookie, "PUT", tid, "/items", sent(answers))


def review(h: Harness, me: authoring.Teacher, tid: str, answers: dict[int, list[str]]) -> Result:
    return call(h, me.cookie, "POST", tid, "/review", sent(answers))


def post(h: Harness, me: authoring.Teacher, tid: str, action: str) -> Result:
    return call(h, me.cookie, "POST", tid, f"/{action}")


def key_file(h: Harness, tid: str, *lines: str, layer: bool | None = True, data: bytes | None = None) -> UUID:
    """A stored key file, one answer line per line of text."""
    asset_id = asset(h, tid, "key_source")
    storage_key = f"tests/{tid}/{uuid4()}.pdf"
    h.owner_rows(
        "update test_assets set storage_key = %s, has_text_layer = %s, page_count = 1 where id = %s",
        (storage_key, layer, asset_id),
    )
    h.store.objects[storage_key] = data or make_pdf(text=") Tj /F1 7 Tf 0 -8 Td (".join(lines))
    return asset_id


def approve_file(h: Harness, asset_id: UUID) -> None:
    h.owner_rows(
        "update test_assets set ocr_approved_at = now(), ocr_approved_by = teacher_id where id = %s",
        (asset_id,),
    )


def jobs(h: Harness, asset_id: UUID) -> list[Json]:
    return h.owner_rows("select * from ocr_jobs where asset_id = %s", (asset_id,))


def scan(h: Harness, me: authoring.Teacher, tid: str, *lines: str, **line: Any) -> Json:
    """Scans the key file and lets the worker read `lines` from it. Returns the finished job."""
    [file] = h.owner_rows("select id from test_assets where test_id = %s and kind = 'key_source'", (tid,))
    assert post(h, me, tid, "scan").status == 202
    fields: Json = {"bbox": BOX, "confidence": 0.99} | line
    page = OcrPage(page=1, text="", lines=[OcrLine(text=text, **fields) for text in lines])
    clock = Clock(h.now)
    assert run_once(h.db.app_pool, h.store, FakeProvider(result=[page]), clock) is True
    [done] = jobs(h, file["id"])
    return done


# ---- reading the key ----


def test_key_json(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    empty = get(h, me, tid, "/key")
    assert empty == {"version": None, "approvedAt": None, "items": [], "keyRevision": 0, "scan": None,
                     "source": None}  # fmt: skip
    assert list(empty) == ["version", "approvedAt", "items", "keyRevision", "scan", "source"]

    asset(h, tid, "student_pdf", pages=9)
    add_key(h, tid, {1: (["old"], "manual", True, False)})
    add_key(
        h,
        tid,
        {12: (["Moss", "fern"], "scan", False, True), 2: (["TRUE"], "text_layer", True, False)},
        version=2,
    )
    file = key_file(h, tid, layer=None)
    approve_file(h, file)
    job(h, file, "queued")
    found = get(h, me, tid, "/key")
    region = {"sourcePage": 3, "sourceBbox": OLD_BOX}
    questions = h.owner_rows("select number, id::text from questions where test_id = %s", (tid,))
    of = {q["number"]: q["id"] for q in questions}
    assert found == {
        "version": 2,
        "approvedAt": None,
        "items": [
            {"number": 2, "questionId": of[2], "answers": ["TRUE"], "origin": "text_layer", "flagged": False,
             "note": "why", "reviewed": True, "reviewedAt": "2026-01-01T00:00:00Z", **region},
            {"number": 12, "questionId": of[12], "answers": ["Moss", "fern"], "origin": "scan",
             "flagged": True, "note": "why", "reviewed": False, "reviewedAt": None, **region},
        ],
        "keyRevision": 0,
        "scan": {"state": "queued", "errorCode": "e_queued"},
        "source": {"kind": "key_source", "pageCount": 1, "hasTextLayer": None, "revision": str(file)},
    }  # fmt: skip
    assert list(found["items"][0]) == [
        "number", "questionId", "answers", "origin", "flagged", "note", "reviewed", "reviewedAt",
        "sourcePage", "sourceBbox",
    ]  # fmt: skip
    assert list(found["source"]) == ["kind", "pageCount", "hasTextLayer", "revision"]


def test_the_key_of_a_finished_test_can_still_be_read(h: Harness, me: authoring.Teacher) -> None:
    tid = authoring.ready(h, me)
    assert publish(h, me, tid).status == 200
    [row] = h.owner_rows("select approved_at from keys.answer_key_versions where test_id = %s", (tid,))
    for status in ("published", "archived"):
        set_status(h, tid, status)
        found = get(h, me, tid, "/key")
        assert (found["version"], len(found["items"])) == (1, 2)
        assert found["approvedAt"] == row["approved_at"].isoformat().replace("+00:00", "Z")


def test_the_scan_shown_is_the_latest_that_could_run(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    job(h, asset(h, tid, "student_pdf", approved=True), "running", attempts=1)
    file = key_file(h, tid, layer=False)

    def shown() -> Any:
        return get(h, me, tid, "/key")["scan"]

    for state, attempts in [("queued", 0), ("running", 1), ("failed", 0)]:
        job(h, file, state, attempts=attempts)
    assert shown() is None
    job(h, file, "done", attempts=1, age=20)  # sent before approval existed
    assert shown() == {"state": "done", "errorCode": "e_done"}
    job(h, file, "failed", attempts=1, age=10)
    assert shown() == {"state": "failed", "errorCode": "e_failed"}
    h.owner_rows("delete from ocr_jobs where asset_id = %s", (file,))
    approve_file(h, file)
    job(h, file, "running", age=5)
    job(h, file, "done", attempts=1, age=9)
    assert shown() == {"state": "running", "errorCode": "e_running"}


def test_reading_the_key_waits_for_a_file_swap_and_then_shows_the_new_file(
    h: Harness, me: authoring.Teacher
) -> None:
    tid = new_test(h, me.cookie)
    add_key(h, tid, {1: (["old"], "text_layer", False, False)})
    old, new = key_file(h, tid), uuid4()
    res = while_locked(
        h,
        f"{TEST_ROW} for update",
        f"""with moved as (update test_assets set id = '{new}' where id = '{old}')
            update keys.answer_key_items set flagged = true where version_id =
              (select id from keys.answer_key_versions where test_id = %(id)s)""",
        {"id": tid},
        lambda: call(h, me.cookie, "GET", tid, ""),
    )
    assert res.status == 200
    assert (res.json["source"]["revision"], res.json["items"][0]["flagged"]) == (str(new), True)


def test_two_people_can_read_the_key_at_once(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    with psycopg.connect(h.db.url) as other:
        # A request that waits for the lock gets it when this connection is cut, which fails the test.
        other.execute("set idle_in_transaction_session_timeout = '5s'")
        other.execute("select 1 from tests where id = %s for share", (tid,))
        assert get(h, me, tid, "/key")["version"] is None


def test_the_key_of_another_teacher_is_not_found(h: Harness, me: authoring.Teacher) -> None:
    for cookie, tid in [(me.stranger, me.other_test), (me.cookie, str(uuid4()))]:
        assert answer(call(h, cookie, "GET", tid, "")) == error(404, "not_found")


# ---- which error wins ----

BAD_ITEMS: list[Json] = [
    {},
    {"items": []},
    {"items": [{"number": 1, "answers": ["A"]}], "pasted": "1. A"},
    {"items": [{"number": 0, "answers": ["A"]}]},
    {"items": [{"number": 201, "answers": ["A"]}]},
    {"items": [{"number": 1, "answers": []}]},
    {"items": [{"number": 1, "answers": ["A", " "]}]},
    {"items": [{"number": 1, "answers": ["a\x00b"]}]},
    {"items": [{"number": 1, "answers": ["A"]}, {"number": 1, "answers": ["A"]}]},
    {"pasted": ""},
    {"pasted": "1. A\n1. A"},
    {"pasted": "no number"},
    {"pasted": "1. " + "a" * 20_000},
]


@pytest.mark.parametrize("body", BAD_ITEMS)
def test_typed_answers_are_read_before_the_test_is_looked_up(
    h: Harness, me: authoring.Teacher, body: Json
) -> None:
    assert answer(call(h, me.cookie, "PUT", str(uuid4()), "/items", body)) == error(400, "invalid_input")


def test_which_error_wins_on_typed_answers(h: Harness, me: authoring.Teacher) -> None:
    tid, done = new_test(h, me.cookie), new_test(h, me.cookie)
    set_status(h, done, "published")
    before = everything(h)
    unknown = sent({1: ["A"], 11: ["A"]})  # question 11 exists only in the other test
    assert answer(call(h, me.stranger, "PUT", tid, "/items", unknown)) == error(404, "not_found")
    assert answer(call(h, me.cookie, "PUT", done, "/items", unknown)) == error(409, "test_locked")
    assert answer(call(h, me.cookie, "PUT", tid, "/items", unknown)) == error(400, "invalid_input")
    pasted = {"pasted": "1. A\n11. A"}
    assert answer(call(h, me.cookie, "PUT", tid, "/items", pasted)) == error(400, "invalid_input")
    assert everything(h) == before


def test_which_error_wins_on_a_review(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    file = key_file(h, tid, layer=False)
    approve_file(h, file)
    job(h, file, "queued")
    twice = {"items": [{"number": 1, "answers": ["A"]}] * 2}
    one = {1: ["moss"]}

    assert answer(call(h, me.cookie, "POST", str(uuid4()), "/review", twice)) == error(400, "invalid_input")
    assert answer(call(h, me.stranger, "POST", tid, "/review", sent(one))) == error(404, "not_found")
    set_status(h, tid, "published")
    assert answer(review(h, me, tid, one)) == error(409, "test_locked")
    set_status(h, tid, "draft")
    assert answer(review(h, me, tid, one)) == error(400, "invalid_input")  # no key yet
    # An older version does not count: number 3 is only there.
    add_key(h, tid, {3: (["moss"], "manual", False, False)})
    add_key(h, tid, {n: (["moss"], "scan", False, True) for n in (1, 2)}, version=2)
    before = everything(h)
    assert answer(review(h, me, tid, {1: ["fern"], 3: ["moss"]})) == error(409, "ocr_in_progress")
    h.owner_rows("update ocr_jobs set state = 'done' where asset_id = %s", (file,))
    assert answer(review(h, me, tid, {1: ["fern"], 3: ["moss"]})) == error(400, "invalid_input")
    assert answer(review(h, me, tid, {1: ["moss"], 2: ["fern"]})) == error(409, "key_changed")
    h.owner_rows("update ocr_jobs set state = 'queued' where asset_id = %s", (file,))
    assert everything(h) == before


def test_which_error_wins_on_an_import(
    h: Harness, me: authoring.Teacher, bare: TestClient, storage: Storage  # noqa: F811
) -> None:
    def both(tid: str, cookie: str = me.cookie) -> tuple[int, Any]:
        """The answer, which is the same on a server without file storage."""
        res = bare.post(f"/api/tests/{tid}/key/import", headers={"cookie": cookie})
        assert answer(call(h, cookie, "POST", tid, "/import")) == (res.status_code, res.json())
        return res.status_code, res.json()

    tid = new_test(h, me.cookie)
    asset(h, tid, "student_pdf")
    h.owner_rows("update test_assets set has_text_layer = true where test_id = %s", (tid,))
    assert both(tid, me.stranger) == error(404, "not_found")
    set_status(h, tid, "published")
    assert both(tid) == error(409, "test_locked")
    set_status(h, tid, "draft")
    assert both(tid) == error(409, "key_source_missing")
    file = key_file(h, tid, "1. moss", layer=None)
    assert both(tid) == error(409, "key_no_text_layer")
    h.owner_rows("update test_assets set has_text_layer = false where id = %s", (file,))
    assert both(tid) == error(409, "key_no_text_layer")
    assert storage.calls == []
    h.owner_rows("update test_assets set has_text_layer = true where id = %s", (file,))
    before = everything(h)
    res = bare.post(f"/api/tests/{tid}/key/import", headers={"cookie": me.cookie})
    assert (res.status_code, res.json()) == error(503, "storage_unavailable")
    assert everything(h) == before
    assert post(h, me, tid, "import").status == 200


def test_which_error_wins_on_a_scan(h: Harness, me: authoring.Teacher, bare: TestClient) -> None:  # noqa: F811
    tid = new_test(h, me.cookie)
    asset(h, tid, "student_pdf", approved=True)
    assert answer(call(h, me.stranger, "POST", tid, "/scan")) == error(404, "not_found")
    set_status(h, tid, "published")
    assert answer(post(h, me, tid, "scan")) == error(409, "test_locked")
    set_status(h, tid, "draft")
    assert answer(post(h, me, tid, "scan")) == error(409, "key_source_missing")
    file = key_file(h, tid, layer=None)
    approve_file(h, file)
    job(h, file, "queued")
    before = everything(h)
    assert answer(post(h, me, tid, "scan")) == error(409, "key_has_text_layer")
    h.owner_rows("update test_assets set has_text_layer = true where id = %s", (file,))
    assert answer(post(h, me, tid, "scan")) == error(409, "key_has_text_layer")
    h.owner_rows("update test_assets set has_text_layer = false where id = %s", (file,))
    assert answer(post(h, me, tid, "scan")) == error(409, "ocr_in_progress")
    h.owner_rows("update test_assets set has_text_layer = null where id = %s", (file,))
    assert everything(h) == before
    h.owner_rows("update test_assets set has_text_layer = false where id = %s", (file,))
    h.owner_rows("delete from ocr_jobs where asset_id = %s", (file,))
    # Asking for a scan reads no file.
    assert bare.post(f"/api/tests/{tid}/key/scan", headers={"cookie": me.cookie}).status_code == 202


@pytest.mark.parametrize(
    ("kind", "approved", "state", "blocks"),
    [
        ("key_source", True, "queued", True),
        ("key_source", True, "running", True),
        ("key_source", True, "done", False),
        ("key_source", True, "failed", False),
        ("key_source", False, "queued", False),
        ("key_source", False, "running", False),
        ("student_pdf", True, "running", False),
    ],
)
def test_only_a_running_scan_of_an_approved_key_file_blocks(
    h: Harness, me: authoring.Teacher, kind: str, approved: bool, state: str, blocks: bool
) -> None:
    tid = new_test(h, me.cookie)
    add_key(h, tid, {1: (["moss"], "manual", False, False)})
    files = {"key_source": key_file(h, tid, layer=False), "student_pdf": asset(h, tid, "student_pdf")}
    if approved:
        approve_file(h, files[kind])
    job(h, files[kind], state, attempts=1)
    results = [answer(review(h, me, tid, {1: ["moss"]})), answer(post(h, me, tid, "scan"))]
    if blocks:
        assert results == [error(409, "ocr_in_progress")] * 2
    else:
        assert [status for status, _ in results] == [200, 202]


# ---- typed answers ----


def test_typed_answers_are_stored_in_the_newest_version(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    before = {n: (["moss"], "scan", True, True) for n in (1, 2, 3)}
    add_key(h, tid, before)
    add_key(h, tid, before, version=2)
    first, old = items(h, tid, 1), items(h, tid, 2)
    res = put(h, me, tid, {4: [" Fern ", "FERN", "ash"], 2: ["oak"], 1: ["moss"]})
    whole = get(h, me, tid, "/key")
    assert answer(res) == (200, {k: whole[k] for k in ("version", "approvedAt", "items")})
    assert list(res.json) == ["version", "approvedAt", "items"]
    unread = {"reviewed_at": None, "reviewed_by": None, "source_page": None, "source_bbox": None}
    now = {"origin": "manual", "corrected_revision": 1}
    new = old[1] | unread | {"question_number": 4, "answers": ["Fern", "ash"], "note": None, "flagged": False}
    assert items(h, tid, 2) == {
        1: old[1] | now,
        2: old[2] | unread | now | {"answers": ["oak"]},
        3: old[3],
        4: new | now,
    }
    assert items(h, tid, 1) == first
    assert audit(h, tid)[2:] == [("key.update", None, {"questions": [1, 2, 4], "count": 3})]


def test_the_first_typed_answers_start_version_1(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    res = call(h, me.cookie, "PUT", tid, "/items", {"pasted": "2) fern; ash\n\n1. moss"})
    assert (res.status, res.json["version"]) == (200, 1)
    assert [(i["number"], i["answers"], i["origin"]) for i in res.json["items"]] == [
        (1, ["moss"], "manual"),
        (2, ["fern", "ash"], "manual"),
    ]
    versions = h.owner_rows("select * from keys.answer_key_versions where test_id = %s", (tid,))
    assert [(v["version"], v["teacher_id"], v["approved_at"]) for v in versions] == [(1, me.id, None)]


# ---- review ----


def test_a_review_marks_exactly_the_answers_sent(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    stored: Stored = {
        1: (["Moss", "fern"], "scan", False, True),
        2: (["ash"], "manual", True, True),
        3: (["oak"], "text_layer", False, True),
    }
    add_key(h, tid, stored)
    add_key(h, tid, stored, version=2)
    first, old = items(h, tid, 1), items(h, tid, 2)
    res = review(h, me, tid, {2: ["ash"], 1: ["Moss", "fern"]})
    whole = get(h, me, tid, "/key")
    assert answer(res) == (200, {k: whole[k] for k in ("version", "approvedAt", "items")})
    done = {"reviewed_at": h.now, "reviewed_by": me.id, "flagged": False}
    # So that a pick of a page that had not seen this is not taken for a newer one. -1: from no page.
    done |= {"corrected_revision": 1, "corrected_page": -1, "corrected_number": 0}
    assert items(h, tid, 2) == {1: old[1] | done, 2: old[2] | done, 3: old[3]}
    assert items(h, tid, 1) == first
    assert audit(h, tid)[2:] == [("key.review", None, {"questions": [1, 2], "count": 2})]


@pytest.mark.parametrize(
    "seen", [["fern", "Moss"], ["moss", "fern"], ["Moss"], ["Moss", "fern", "fern"], [" Moss", "fern"], []]
)
def test_the_answers_seen_must_be_the_stored_ones_exactly(
    h: Harness, me: authoring.Teacher, seen: list[str]
) -> None:
    tid = new_test(h, me.cookie)
    add_key(h, tid, {1: (["Moss", "fern"], "scan", False, True), 2: (["ash"], "scan", False, True)})
    before = everything(h)
    assert answer(review(h, me, tid, {2: ["ash"], 1: seen})) == error(409, "key_changed")
    assert everything(h) == before


# ---- import and scan: what happens to each answer ----


def test_a_file_never_replaces_what_the_teacher_typed_or_reviewed(
    h: Harness, me: authoring.Teacher
) -> None:
    for origin in ("text_layer", "scan"):
        lines = [
            "1. moss",
            "2. one two three",
            "3. fern",
            "4.",
            "5.",
            "6. other",
            "7. wrong",
            "8. agree",
            "9.",
            "10. moss",
            "11. extra",
            "13. case",
        ]
        stored: Stored = {
            3: (["old"], "import", False, True),
            4: (["same"], "import", False, False),
            6: (["typed"], "manual", False, False),
            7: (["right"], "manual", True, False),
            8: (["agree"], "scan", True, False),
            9: (["TRUE"], "text_layer", True, False),
            12: (["alone"], "scan", False, False),
            13: (["Case"], "import", True, False),
        }
        tid = new_test(h, me.cookie)
        add_key(h, tid, {n: (["first"], "manual", True, False) for n in NUMBERS})
        add_key(h, tid, stored, version=2)
        first, old = items(h, tid, 1), items(h, tid, 2)
        if origin == "text_layer":
            key_file(h, tid, *lines)
            counts = {"filled": 4, "flagged": 4, "kept": 5, "unmatched": 1}
            res = post(h, me, tid, "import")
            notes, others = res.json.pop("notes"), res.json.pop("unmatchedNumbers")
            assert answer(res) == (200, {**counts, "conflicts": [7, 9, 13]})
            assert [n["number"] for n in notes if n["reason"] == "conflict"] == [7, 9, 13]
            assert len(others) == 1
            assert audit(h, tid)[2:] == [("key.import", None, counts)]
        else:
            key_file(h, tid, layer=False)
            done = scan(h, me, tid, *lines)
            assert (done["state"], done["error_code"]) == ("done", None)
            assert audit(h, tid)[2:] == [("key.scan", None, {"ocrApproved": True})]

        new = items(h, tid, 2)
        boxes = {n: new[n].pop("source_bbox") for n in (1, 2, 3, 4, 10)}
        if origin == "scan":
            assert list(boxes.values()) == [list(BOX)] * 5
        else:
            assert all(box is not None and box != OLD_BOX for box in boxes.values())
            assert boxes[1][3] < boxes[2][3] < boxes[3][3] < boxes[4][3]  # each from its own line
        read = {k: v for k, v in old[6].items() if k != "source_bbox"} | {"origin": origin, "source_page": 1}
        read |= {"corrected_revision": 1}
        fresh = read | {"note": None}
        assert new == {
            1: fresh | {"question_number": 1, "answers": ["moss"], "flagged": False},
            2: fresh | {"question_number": 2, "answers": ["one two three"], "flagged": True},
            3: read | {"question_number": 3, "answers": ["fern"], "flagged": False},
            4: read | {"question_number": 4, "answers": ["same"], "flagged": True, "origin": "import",
                       "corrected_revision": None},
            6: old[6],
            7: old[7] | {"flagged": True},
            8: old[8],
            9: old[9] | {"flagged": True},
            10: fresh | {"question_number": 10, "answers": ["moss"], "flagged": True},
            12: old[12],
            13: old[13] | {"flagged": True},
        }  # fmt: skip
        assert items(h, tid, 1) == first


def versions(h: Harness, tid: str) -> int:
    return len(h.owner_rows("select 1 from keys.answer_key_versions where test_id = %s", (tid,)))


@pytest.mark.parametrize(
    ("line", "counts", "state"),
    [
        ("11. extra", {"filled": 0, "flagged": 0, "kept": 0, "unmatched": 1}, "failed"),
        ("5.", {"filled": 0, "flagged": 1, "kept": 0, "unmatched": 0}, "done"),
        ("Answers", {"filled": 0, "flagged": 0, "kept": 0, "unmatched": 0}, "failed"),
        ("5. moss", {"filled": 1, "flagged": 0, "kept": 0, "unmatched": 0}, "done"),
    ],
)
def test_a_file_with_nothing_usable_starts_no_key(
    h: Harness, me: authoring.Teacher, line: str, counts: Json, state: str
) -> None:
    read, scanned = new_test(h, me.cookie), new_test(h, me.cookie)
    key_file(h, read, line)
    key_file(h, scanned, layer=False)
    res = post(h, me, read, "import")
    assert (res.json.pop("notes"), res.json.pop("unmatchedNumbers")) == ([], [11] * counts["unmatched"])
    assert answer(res) == (200, counts | {"conflicts": []})
    done = scan(h, me, scanned, line)
    assert (done["state"], done["error_code"]) == (state, "no_answers_found" if state == "failed" else None)
    assert (versions(h, read), versions(h, scanned)) == (counts["filled"], counts["filled"])


def test_a_scan_that_agrees_with_the_teacher_has_found_answers(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    add_key(h, tid, {1: (["moss"], "manual", True, False)})
    key_file(h, tid, layer=False)
    before = items(h, tid)
    assert scan(h, me, tid, "1. moss")["state"] == "done"
    assert items(h, tid) == before


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_a_box_that_is_not_a_number_is_not_stored(h: Harness, me: authoring.Teacher, bad: float) -> None:
    tid = new_test(h, me.cookie)
    key_file(h, tid, layer=False)
    assert scan(h, me, tid, "1. moss", bbox=(0.1, bad, 0.3, 0.4))["state"] == "done"
    row = items(h, tid)[1]
    assert (row["answers"], row["source_page"], row["source_bbox"]) == (["moss"], 1, None)
    assert row["flagged"] is False


@pytest.mark.parametrize(
    ("confidence", "flagged"), [(0.9, False), (0.89, True), (None, True), (math.nan, True)]
)
def test_an_answer_the_scan_is_unsure_of_is_flagged(
    h: Harness, me: authoring.Teacher, confidence: float | None, flagged: bool
) -> None:
    tid = new_test(h, me.cookie)
    key_file(h, tid, layer=False)
    scan(h, me, tid, "1. moss", confidence=confidence)
    assert items(h, tid)[1]["flagged"] is flagged


def test_a_missing_first_answer_is_taken_from_the_repeat(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    key_file(h, tid, "1.", "1. moss", "2. fern", "3. MOSS; moss; ;ash")
    assert post(h, me, tid, "import").json["filled"] == 3
    found = {n: (row["answers"], row["flagged"]) for n, row in items(h, tid).items()}
    assert found == {1: (["moss"], True), 2: (["fern"], False), 3: (["MOSS", "ash"], True)}


@pytest.mark.parametrize(
    ("call", "result"),
    [("FPDFText_GetCharBox", 0), ("FPDF_PageToDevice", 0), ("FPDFText_IsGenerated", 1)],
)
def test_a_line_that_cannot_be_placed_has_a_page_and_no_box(
    h: Harness, me: authoring.Teacher, monkeypatch: pytest.MonkeyPatch, call: str, result: int
) -> None:
    tid = new_test(h, me.cookie)
    key_file(h, tid, "1. moss")
    monkeypatch.setattr(pdfium_c, call, lambda *_: result)
    assert post(h, me, tid, "import").json["filled"] == 1
    row = items(h, tid)[1]
    assert (row["source_page"], row["source_bbox"], row["flagged"]) == (1, None, False)


def test_blank_lines_and_pages_are_skipped(
    h: Harness, me: authoring.Teacher, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = new_test(h, me.cookie)
    key_file(h, tid, data=make_pdf(3, "anything"))
    texts = iter(["1. moss\r\n \r\n2. fern", "", "\x0c\n3. ash \U0001f33f"])
    monkeypatch.setattr(pdfium.PdfTextPage, "get_text_range", lambda _: next(texts))
    assert post(h, me, tid, "import").json["filled"] == 3
    found = {n: (row["answers"], row["source_page"]) for n, row in items(h, tid).items()}
    assert found == {1: (["moss"], 1), 2: (["fern"], 1), 3: (["ash \U0001f33f"], 3)}


# ---- import: two transactions with the download between them ----


def test_the_file_is_read_without_the_lock_or_a_connection(
    h: Harness, me: authoring.Teacher, storage: Storage  # noqa: F811
) -> None:
    """`storage` also checks that no connection is held during the download."""
    tid = new_test(h, me.cookie)
    file = key_file(h, tid, "1. moss")
    seen: list[int] = []

    def during() -> None:
        with psycopg.connect(h.db.url) as other:
            for row in (TEST_ROW, KEY_ASSET):
                other.execute(f"{row} for update nowait".encode(), {"id": tid})
            seen.append(versions(h, tid))

    storage.during["get"] = during
    assert post(h, me, tid, "import").status == 200
    [stored] = h.owner_rows("select storage_key from test_assets where id = %s", (file,))
    assert (seen, storage.calls) == ([0], [("get", stored["storage_key"])])


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("update tests set status = 'published' where id = %(id)s", error(409, "test_locked")),
        ("update tests set status = 'archived' where id = %(id)s", error(409, "test_locked")),
        ("delete from tests where id = %(id)s", error(404, "not_found")),
        (
            "delete from test_assets where test_id = %(id)s and kind = 'key_source'",
            error(409, "key_source_missing"),
        ),
        (
            "update test_assets set id = gen_random_uuid() where test_id = %(id)s and kind = 'key_source'",
            error(409, "key_source_changed"),
        ),
    ],
    ids=["published", "archived", "deleted", "file removed", "file replaced"],
)
def test_a_change_while_the_file_was_read_stops_the_import(
    h: Harness,
    me: authoring.Teacher,
    storage: Storage,  # noqa: F811
    change: str,
    expected: tuple[int, Any],
) -> None:
    tid = new_test(h, me.cookie)
    if "delete from tests" not in change:  # a test with a key cannot be deleted
        add_key(h, tid, {1: (["old"], "scan", False, False)})
    asset(h, tid, "student_pdf")
    key_file(h, tid, "1. moss 2. fern")
    after: list[Any] = []

    def during() -> None:
        with psycopg.connect(h.db.url) as other:
            other.execute(change.encode(), {"id": tid})
        after.append(everything(h))

    storage.during["get"] = during
    assert answer(post(h, me, tid, "import")) == expected
    assert [everything(h)] == after


def test_the_import_decides_on_the_key_as_it_is_after_the_reading(
    h: Harness, me: authoring.Teacher, storage: Storage  # noqa: F811
) -> None:
    tid = new_test(h, me.cookie)
    add_key(h, tid, {1: (["old"], "scan", False, False)})
    file = key_file(h, tid, "1. moss")

    def during() -> None:
        assert review(h, me, tid, {1: ["old"]}).status == 200
        # Only a new file counts as a change, not what is known about it.
        h.owner_rows("update test_assets set has_text_layer = null where id = %s", (file,))

    storage.during["get"] = during
    res = post(h, me, tid, "import")
    assert answer(res) == (
        200,
        {
            "filled": 0,
            "flagged": 0,
            "kept": 1,
            "unmatched": 0,
            "conflicts": [1],
            "notes": [{"number": 1, "reason": "conflict", "file": ["moss"]}],
            "unmatchedNumbers": [],
        },
    )
    assert items(h, tid)[1]["answers"] == ["old"]


def test_the_second_half_of_an_import_locks_the_test_again(
    h: Harness, me: authoring.Teacher, storage: Storage  # noqa: F811
) -> None:
    tid = new_test(h, me.cookie)
    key_file(h, tid, "1. moss")
    held: list[Any] = []

    def hold() -> None:
        held.append(lock_held(h, f"{TEST_ROW} for update", tid, free=[KEY_ASSET]))
        held[0].__enter__()

    storage.during["get"] = hold
    assert post(h, me, tid, "import").status == 200
    held[0].__exit__(None, None, None)


def fail() -> None:
    raise RuntimeError("storage is down")


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (None, error(503, "storage_unavailable")),
        (b"%PDF-1.4 not really", error(422, "corrupt_pdf")),
        (make_pdf(encrypted=True), error(422, "corrupt_pdf")),
    ],
    ids=["no download", "broken file", "file with a password"],
)
def test_a_file_that_cannot_be_read_changes_nothing(
    h: Harness,
    me: authoring.Teacher,
    storage: Storage,  # noqa: F811
    data: bytes | None,
    expected: tuple[int, Any],
) -> None:
    tid = new_test(h, me.cookie)
    key_file(h, tid, data=data)
    if data is None:
        storage.during["get"] = fail
    before = everything(h)
    assert answer(post(h, me, tid, "import")) == expected
    assert everything(h) == before


# ---- scan ----


def test_a_scan_approves_this_file_and_replaces_its_jobs(h: Harness, me: authoring.Teacher) -> None:
    tid = new_test(h, me.cookie)
    student = asset(h, tid, "student_pdf")
    job(h, student, "failed", attempts=3)
    file = key_file(h, tid, layer=False)
    for state in ("failed", "done"):
        job(h, file, state, attempts=1)
    before = jobs(h, student)
    old = {j["id"] for j in jobs(h, file)}
    res = post(h, me, tid, "scan")
    assert answer(res) == (202, {"state": "queued", "errorCode": None})
    assert list(res.json) == ["state", "errorCode"]
    [new] = jobs(h, file)
    assert new["id"] not in old
    assert (new["teacher_id"], new["state"], new["attempts"], new["error_code"]) == (me.id, "queued", 0, None)
    assert jobs(h, student) == before
    approvals = h.owner_rows(
        "select id, ocr_approved_at as at, ocr_approved_by as by from test_assets where test_id = %s", (tid,)
    )
    assert {r["id"]: (r["at"], r["by"]) for r in approvals} == {
        file: (h.now, me.id),
        student: (None, None),
    }
    assert audit(h, tid)[2:] == [("key.scan", None, {"ocrApproved": True})]
    assert get(h, me, tid, "/key")["scan"] == {"state": "queued", "errorCode": None}


# ---- locks, order of writes, all or nothing ----

Action = Callable[[Harness, authoring.Teacher, str], Result]
ACTIONS: dict[str, Action] = {
    "type": lambda h, me, tid: put(h, me, tid, {1: ["ash"]}),
    "review": lambda h, me, tid: review(h, me, tid, {1: ["moss"]}),
    "import": lambda h, me, tid: post(h, me, tid, "import"),
    "scan": lambda h, me, tid: post(h, me, tid, "scan"),
}


def prepared(h: Harness, me: authoring.Teacher, action: str) -> str:
    tid = new_test(h, me.cookie)
    add_key(h, tid, {1: (["moss"], "scan", False, True)})
    file = key_file(h, tid, "1. fern", layer=action != "scan")
    if action == "scan":
        job(h, file, "failed", attempts=3)
    return tid


@pytest.mark.parametrize("action", ACTIONS)
def test_a_change_waits_and_then_sees_the_published_test(
    h: Harness, me: authoring.Teacher, action: str
) -> None:
    tid = prepared(h, me, action)
    before = rows_of(h, tid)[1:]
    res = while_locked(
        h,
        f"{TEST_ROW} for update",
        "update tests set status = 'published' where id = %(id)s",
        {"id": tid},
        lambda: ACTIONS[action](h, me, tid),
    )
    assert answer(res) == error(409, "test_locked")
    assert rows_of(h, tid)[1:] == before


def test_a_review_compares_with_the_answers_saved_just_before_it(h: Harness, me: authoring.Teacher) -> None:
    tid = prepared(h, me, "review")
    res = while_locked(
        h,
        f"{TEST_ROW} for update",
        """update keys.answer_key_items set answers = '{fern}' where version_id =
             (select id from keys.answer_key_versions where test_id = %(id)s)""",
        {"id": tid},
        lambda: review(h, me, tid, {1: ["moss"]}),
    )
    assert answer(res) == error(409, "key_changed")


def test_a_scan_locks_the_test_then_its_jobs_then_the_file(h: Harness, me: authoring.Teacher) -> None:
    tid = prepared(h, me, "scan")
    with lock_held(h, f"{TEST_ROW} for update", tid, free=[KEY_ASSET, KEY_JOB]):
        assert post(h, me, tid, "scan").status == 202
    h.owner_rows("update ocr_jobs set state = 'failed' where state = 'queued'")
    with lock_held(h, f"{KEY_JOB} for update", tid, free=[KEY_ASSET], taken=[TEST_ROW]):
        assert post(h, me, tid, "scan").status == 202


def test_the_order_of_the_writes(
    h: Harness, me: authoring.Teacher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(authoring, "TABLES", (*authoring.TABLES, "test_assets", "ocr_jobs"))
    found = {}
    for action, request in ACTIONS.items():
        tid = prepared(h, me, action)
        with steps(h) as done:
            assert request(h, me, tid).status in (200, 202)
        found[action] = done
    assert found == {
        "type": ["update tests", "update answer_key_items", "insert audit_log"],
        "review": ["update tests", "update answer_key_items", "insert audit_log"],
        "import": ["update tests", "update answer_key_items", "insert audit_log"],
        "scan": ["delete ocr_jobs", "update test_assets", "insert ocr_jobs", "insert audit_log"],
    }
    tid = new_test(h, me.cookie)
    key_file(h, tid, "1. moss")
    with steps(h) as first:
        assert post(h, me, tid, "import").status == 200
    assert first == [
        "insert answer_key_versions",
        "update tests",
        "insert answer_key_items",
        "update answer_key_items",
        "insert audit_log",
    ]


@pytest.mark.parametrize(
    ("action", "table", "event"),
    [
        ("type", "keys.answer_key_items", "insert"),
        ("type", "audit_log", "insert"),
        ("review", "keys.answer_key_items", "update"),
        ("review", "audit_log", "insert"),
        ("import", "keys.answer_key_items", "update"),
        ("import", "audit_log", "insert"),
        ("scan", "test_assets", "update"),
        ("scan", "ocr_jobs", "insert"),
        ("scan", "audit_log", "insert"),
    ],
)
def test_when_one_step_fails_nothing_is_written(
    h: Harness, me: authoring.Teacher, action: str, table: str, event: str
) -> None:
    tid = prepared(h, me, action)
    before = everything(h)
    with broken(h, table, event):
        assert answer(ACTIONS[action](h, me, tid)) == error(500, "internal_error")
    assert everything(h) == before
    assert ACTIONS[action](h, me, tid).status in (200, 202)


# ---- answers stay out of the audit and the log ----


def test_no_answer_reaches_the_audit_or_the_log(
    h: Harness, me: authoring.Teacher, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    tid = new_test(h, me.cookie)
    file = key_file(h, tid, "1. zebra1", "2. zebra2")
    assert put(h, me, tid, {3: ["zebra3"]}).status == 200
    assert post(h, me, tid, "import").json["filled"] == 2
    assert review(h, me, tid, {1: ["zebra1"], 3: ["zebra3"]}).status == 200
    assert answer(review(h, me, tid, {2: ["zebra9"]})) == error(409, "key_changed")
    h.owner_rows("update test_assets set has_text_layer = false where id = %s", (file,))
    assert scan(h, me, tid, "1. zebra4", "2. zebra5")["state"] == "done"
    assert "zebra" in str(get(h, me, tid, "/key"))
    actions = [action for action, *_ in audit(h, tid)[2:]]
    assert actions == ["key.update", "key.import", "key.review", "key.scan"]
    assert "zebra" not in str(h.owner_rows("select * from audit_log"))
    assert "zebra" not in caplog.text
