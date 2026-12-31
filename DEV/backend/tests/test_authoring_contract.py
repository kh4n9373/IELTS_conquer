"""What the test (Đề) API promises: exact JSON, which error wins, locks, audit and one transaction."""

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fakes import make_pdf
from fastapi.testclient import TestClient
from test_assignment_contract import answer, error, while_locked
from test_ocr_worker import Clock, FakeProvider
from test_schema_import import example

from conftest import Harness, Result
from npa_api.authoring.application.structure import StructureBody
from npa_api.worker import run_once

Json = dict[str, Any]
SENT = "select action, before, after from audit_log where entity_id = %s order by created_at, id"
NEW: Json = {
    "title": "Forest",
    "sourceType": "licensed",
    "testType": "course",
    "durationMinutes": 45,
    "authoring": "manual",
}
CHOICE: Json = {
    "number": 1,
    "questionType": "multiple_choice",
    "prompt": "Pick one",
    "options": ["red", "blue"],
}
WORDS: Json = {"number": 2, "questionType": "short_answer", "wordLimit": 2, "prompt": "Name it"}
TFNG = {"questionType": "tfng"}
TABLES = ("tests", "sections", "questions", "keys.answer_key_versions", "keys.answer_key_items", "audit_log")


@dataclass(frozen=True)
class Teacher:
    id: UUID
    cookie: str
    stranger: str  # another teacher's cookie
    other_test: str  # a ready test of the same teacher: nothing below may read or change it


@pytest.fixture(scope="module")
def me(h: Harness) -> Teacher:
    teacher = h.create_user("au-a@test.local", "teacher")
    h.create_user("au-b@test.local", "teacher")
    cookie = h.login("au-a@test.local")
    other = make(h, cookie)
    noise = [{**CHOICE, "options": ["x", "y", "z"], "answers": ["C"]}, {**WORDS, "answers": ["noise"]}]
    noise.append({"number": 3, "questionType": "tfng", "prompt": "Third", "answers": ["TRUE"]})
    assert save(h, cookie, other, noise).status == 200
    asset(h, other)
    return Teacher(teacher, cookie, h.login("au-b@test.local"), other)


def make(h: Harness, cookie: str, **extra: Any) -> str:
    res = h.call(cookie, "POST", "/api/tests", NEW | extra)
    assert res.status == 201
    return str(res.json["id"])


def save(h: Harness, cookie: str, tid: str, questions: list[Json], **section: Any) -> Result:
    body = {"sections": [{"title": "Part", "body": "Text", "questions": questions, **section}]}
    return h.call(cookie, "PUT", f"/api/tests/{tid}/structure", body)


def ready(h: Harness, me: Teacher) -> str:
    tid = make(h, me.cookie)
    typed = [CHOICE | {"answers": ["B"]}, WORDS | {"answers": ["moss"]}]
    assert save(h, me.cookie, tid, typed).status == 200
    return tid


def publish(h: Harness, me: Teacher, tid: str) -> Result:
    return h.call(me.cookie, "POST", f"/api/tests/{tid}/publish")


def archive(h: Harness, me: Teacher, tid: str) -> Result:
    return h.call(me.cookie, "POST", f"/api/tests/{tid}/archive")


def get(h: Harness, me: Teacher, tid: str, path: str = "") -> Any:
    res = h.call(me.cookie, "GET", f"/api/tests/{tid}{path}")
    assert res.status == 200
    return res.json


def key(h: Harness, me: Teacher, tid: str) -> dict[int, Json]:
    return {i["number"]: i for i in get(h, me, tid, "/key")["items"]}


def blockers(h: Harness, me: Teacher, tid: str) -> list[str]:
    return list(get(h, me, tid, "/readiness")["blockers"])


def audit(h: Harness, tid: str) -> list[tuple[str, Any, Any]]:
    return [(r["action"], r["before"], r["after"]) for r in h.owner_rows(SENT, (tid,))]


def items(h: Harness, tid: str, version: int = 1) -> dict[int, Json]:
    rows = h.owner_rows(
        """select i.* from keys.answer_key_items i join keys.answer_key_versions v on v.id = i.version_id
           where v.test_id = %s and v.version = %s""",
        (tid, version),
    )
    return {r["question_number"]: r for r in rows}


def second_version(h: Harness, tid: str) -> None:
    """Copies version 1 into a version 2."""
    h.owner_rows(
        """insert into keys.answer_key_versions (test_id, teacher_id, version)
           select id, teacher_id, 2 from tests where id = %s""",
        (tid,),
    )
    h.owner_rows(
        """insert into keys.answer_key_items (version_id, teacher_id, question_number, answers, origin,
             reviewed_at, reviewed_by)
           select two.id, i.teacher_id, i.question_number, i.answers, i.origin, i.reviewed_at, i.reviewed_by
           from keys.answer_key_items i join keys.answer_key_versions one on one.id = i.version_id
           join keys.answer_key_versions two on two.test_id = one.test_id and two.version = 2
           where one.test_id = %s and one.version = 1""",
        (tid,),
    )


def asset(h: Harness, tid: str, kind: str = "student_pdf", *, pages: int = 4, approved: bool = False) -> UUID:
    [row] = h.owner_rows(
        """insert into test_assets (test_id, teacher_id, kind, storage_key, sha256, byte_size, page_count,
             has_text_layer, ocr_approved_at, ocr_approved_by)
           select id, teacher_id, %s, 'k', 'h', 1, %s, false, case when %s then now() end,
             case when %s then teacher_id end
           from tests where id = %s returning id""",
        (kind, pages, approved, approved, tid),
    )
    asset_id: UUID = row["id"]
    return asset_id


def job(h: Harness, asset_id: UUID, state: str, *, attempts: int = 0, age: int = 0) -> None:
    h.owner_rows(
        """insert into ocr_jobs (asset_id, teacher_id, state, attempts, error_code, created_at)
           select id, teacher_id, %s, %s, 'e_' || %s, now() - make_interval(mins => %s)
           from test_assets where id = %s""",
        (state, attempts, state, age, asset_id),
    )


# ---- JSON ----


def test_test_json(h: Harness, me: Teacher) -> None:
    res = h.call(me.cookie, "POST", "/api/tests", NEW)
    tid = res.json["id"]
    expected = {
        "id": tid,
        "title": "Forest",
        "authoring": "manual",
        "testType": "course",
        "sourceType": "licensed",
        "status": "draft",
        "durationMinutes": 45,
        "publishedAt": None,
        "createdAt": res.json["createdAt"],
    }
    assert answer(res) == (201, expected)
    assert list(res.json) == list(expected)
    assert h.owner_rows("select teacher_id from tests where id = %s", (tid,)) == [{"teacher_id": me.id}]

    [listed, *others] = h.call(me.cookie, "GET", "/api/tests").json
    assert listed == expected | {"processing": False}
    assert list(listed) == [*expected, "processing"]
    assert me.other_test in [t["id"] for t in others]

    full = get(h, me, tid)
    assert full == expected | {"studentPdf": None, "sections": [], "ocr": None}
    assert list(full) == [*expected, "studentPdf", "sections", "ocr"]

    changed = h.call(me.cookie, "PATCH", f"/api/tests/{tid}", {"title": "River"})
    assert answer(changed) == (200, expected | {"title": "River"})
    assert list(changed.json) == list(expected)


def test_a_test_is_typed_from_a_pdf_unless_told_otherwise(h: Harness, me: Teacher) -> None:
    body = {k: v for k, v in NEW.items() if k != "authoring"}
    assert h.call(me.cookie, "POST", "/api/tests", body).json["authoring"] == "pdf"


def test_the_newest_test_comes_first(h: Harness, me: Teacher) -> None:
    made = [make(h, me.cookie) for _ in range(3)]
    listed = [t["id"] for t in h.call(me.cookie, "GET", "/api/tests").json]
    assert listed[:3] == made[::-1]


def test_structure_json(h: Harness, me: Teacher) -> None:
    tid = make(h, me.cookie)
    asset(h, tid, "key_source", pages=9)
    job(h, asset(h, tid, approved=True), "done", attempts=1)
    first = {
        "title": "One",
        "body": "Text",
        "suggestedMinutes": 20,
        "passagePages": [1, 2],
        "questionPages": [3],
        "unitsPrimary": ["Unit 1"],
        "unitsSecondary": ["Unit 2"],
        "questions": [WORDS | {"number": 3}, CHOICE | {"answerGroup": 1}],
        "ranges": [{"from": 4, "to": 5, "questionType": "tfng"}],
    }
    second = {"title": "Two", "questions": [WORDS | {"answers": ["moss"]}]}
    body = {"sections": [first, second]}
    res = h.call(me.cookie, "PUT", f"/api/tests/{tid}/structure", body)
    assert res.status == 200
    one, two = res.json["sections"]
    choice, *rest = one["questions"]
    assert choice == {
        "id": choice["id"],
        "number": 1,
        "questionType": "multiple_choice",
        "wordLimit": None,
        "answerGroup": 1,
        "prompt": "Pick one",
        "options": ["red", "blue"],
    }
    assert list(choice) == ["id", "number", "questionType", "wordLimit", "answerGroup", "prompt", "options"]
    assert [(q["number"], q["wordLimit"]) for q in rest] == [(3, 2), (4, None), (5, None)]
    assert [q["number"] for q in two["questions"]] == [2]
    names = "id position title body suggestedMinutes passagePages questionPages unitsPrimary unitsSecondary"
    assert list(one) == [*names.split(), "questions", "ranges"]
    assert {k: v for k, v in one.items() if k not in ("id", "questions", "ranges")} == {
        "position": 1,
        **{k: v for k, v in first.items() if k not in ("questions", "ranges")},
    }
    assert one["ranges"] == [
        {"from": 1, "to": 1, "questionType": "multiple_choice", "wordLimit": None, "answerGroup": 1},
        {"from": 3, "to": 3, "questionType": "short_answer", "wordLimit": 2, "answerGroup": None},
        {"from": 4, "to": 5, "questionType": "tfng", "wordLimit": None, "answerGroup": None},
    ]
    assert (two["position"], two["suggestedMinutes"], two["body"], two["unitsPrimary"]) == (2, None, "", [])
    assert res.json["studentPdf"] == {"pageCount": 4, "hasTextLayer": False}
    # Saving the structure answers with the same test, but without the state of its OCR.
    full = get(h, me, tid)
    assert full.pop("ocr") == {"state": "done", "errorCode": "e_done"}
    assert (res.json, list(res.json)) == (full, list(full))
    assert "moss" not in str(res.json)


def test_an_import_answers_with_the_same_json(h: Harness, me: Teacher) -> None:
    tid = make(h, me.cookie)
    res = h.call(me.cookie, "POST", f"/api/tests/{tid}/import", {"json": json.dumps(example())})
    full = get(h, me, tid)
    del full["ocr"]
    assert answer(res) == (200, full)
    assert list(res.json) == list(full)


def test_publish_and_archive_json(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    draft = {k: v for k, v in get(h, me, tid).items() if k not in ("studentPdf", "sections", "ocr")}
    assert get(h, me, tid, "/readiness") == {"ready": True, "blockers": []}
    res = publish(h, me, tid)
    published = draft | {"status": "published", "publishedAt": res.json["publishedAt"]}
    assert answer(res) == (200, published)
    assert datetime.fromisoformat(res.json["publishedAt"]) == h.now
    assert list(res.json) == list(draft)
    # The approved key version is still the one that is read.
    assert get(h, me, tid, "/readiness") == {"ready": True, "blockers": []}
    for _ in range(2):
        gone = archive(h, me, tid)
        assert answer(gone) == (200, published | {"status": "archived"})
        assert list(gone.json) == list(draft)
    assert get(h, me, me.other_test)["status"] == "draft"


@pytest.mark.parametrize(
    ("kind", "state", "approved", "shown"),
    [
        ("student_pdf", "queued", True, True),
        ("student_pdf", "running", True, True),
        ("student_pdf", "done", True, False),
        ("student_pdf", "failed", True, False),
        ("student_pdf", "queued", False, False),
        ("key_source", "queued", True, False),
    ],
)
def test_the_list_shows_processing_only_while_an_approved_pdf_is_read(
    h: Harness, me: Teacher, kind: str, state: str, approved: bool, shown: bool
) -> None:
    tid = make(h, me.cookie)
    job(h, asset(h, tid, kind, approved=approved), state)
    listed = {t["id"]: t["processing"] for t in h.call(me.cookie, "GET", "/api/tests").json}
    assert listed[tid] is shown
    assert listed[me.other_test] is False


def test_ocr_shows_the_latest_job_that_could_run(h: Harness, me: Teacher) -> None:
    tid = make(h, me.cookie)
    job(h, asset(h, tid, "key_source", approved=True), "running")
    assert get(h, me, tid)["ocr"] is None
    pdf = asset(h, tid)
    for hidden in ({"state": "queued"}, {"state": "running", "attempts": 1}, {"state": "failed"}):
        job(h, pdf, **hidden)  # type: ignore[arg-type]
    assert get(h, me, tid)["ocr"] is None
    assert get(h, me, me.other_test)["ocr"] is None
    job(h, pdf, "done", attempts=1, age=20)  # sent before approval existed
    assert get(h, me, tid)["ocr"] == {"state": "done", "errorCode": "e_done"}
    job(h, pdf, "failed", attempts=1, age=10)
    assert get(h, me, tid)["ocr"] == {"state": "failed", "errorCode": "e_failed"}
    h.owner_rows("delete from ocr_jobs where asset_id = %s", (pdf,))
    h.owner_rows(
        "update test_assets set ocr_approved_at = now(), ocr_approved_by = teacher_id where id = %s", (pdf,)
    )
    job(h, pdf, "queued")
    assert get(h, me, tid)["ocr"] == {"state": "queued", "errorCode": "e_queued"}


# ---- which error wins ----


WRITES: list[tuple[str, str, Json | None]] = [
    ("PATCH", "", {"title": "Hacked"}),
    ("PUT", "/structure", {"sections": [{"title": "S", "questions": [CHOICE | {"answers": ["A"]}]}]}),
    ("POST", "/publish", None),
    ("POST", "/archive", None),
]
KEY_ITEM = {"items": [{"number": 1, "answers": ["A"]}]}
# These take the same lock.
KEY_WRITES: list[tuple[str, str, Json | None]] = [
    ("PUT", "/key/items", KEY_ITEM),
    ("POST", "/key/review", KEY_ITEM),
    ("POST", "/key/import", None),
    ("POST", "/key/scan", None),
]


def counts(h: Harness) -> dict[str, int]:
    return {t: h.owner_rows(f"select count(*) as n from {t}")[0]["n"] for t in TABLES}


def upload(h: Harness, cookie: str, tid: str, kind: str) -> tuple[int, Any]:
    h.client.cookies.clear()
    headers = {"content-type": "application/pdf", "cookie": cookie}
    res = h.client.put(f"/api/tests/{tid}/{kind}", content=make_pdf(1), headers=headers)
    return res.status_code, res.json()


def test_another_teacher_gets_404_before_anything_is_written(h: Harness, me: Teacher) -> None:
    draft, done = ready(h, me), ready(h, me)
    assert publish(h, me, done).status == 200
    before = counts(h)
    for tid, cookie in [(draft, me.stranger), (done, me.stranger), (str(uuid4()), me.cookie)]:
        for method, path, body in [*WRITES, *KEY_WRITES, ("GET", "", None), ("GET", "/readiness", None)]:
            res = h.call(cookie, method, f"/api/tests/{tid}{path}", body)
            assert answer(res) == error(404, "not_found"), (method, path)
        for kind in ("pdf", "key-source"):
            assert upload(h, cookie, tid, kind) == error(404, "not_found")
    assert counts(h) == before


@pytest.mark.parametrize("status", ["published", "archived"])
def test_only_a_draft_can_be_changed(h: Harness, me: Teacher, status: str) -> None:
    tid = ready(h, me)
    assert publish(h, me, tid).status == 200
    if status == "archived":
        assert archive(h, me, tid).status == 200
    before = counts(h)
    for method, path, body in [*WRITES[:3], *KEY_WRITES]:
        res = h.call(me.cookie, method, f"/api/tests/{tid}{path}", body)
        assert answer(res) == error(409, "test_locked"), (method, path)
    for kind in ("pdf", "key-source"):
        assert upload(h, me.cookie, tid, kind) == error(409, "test_locked")
    assert counts(h) == before


def test_a_draft_cannot_be_archived(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    before = counts(h)
    assert answer(archive(h, me, tid)) == error(409, "test_not_published")
    assert counts(h) == before
    assert get(h, me, tid)["status"] == "draft"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("", {}),
        ("", {"title": None}),
        ("", {"test_type": "course"}),
        ("", {"title": "x", "durationMinutes": 0}),
        ("", {"sourceType": "stolen"}),
        ("/structure", {}),
        ("/structure", {"sections": [{"title": ""}]}),
        ("/structure", {"sections": [{"title": "S", "ranges": [{"from": 3, "to": 2} | TFNG]}]}),
        ("/structure", {"sections": [{"title": "S", "questions": [CHOICE, CHOICE]}]}),
        ("/structure", {"sections": [{"title": "S", "questions": [CHOICE | {"answers": [" "]}]}]}),
    ],
)
def test_a_bad_body_is_refused_before_the_test_is_looked_up(
    h: Harness, me: Teacher, path: str, body: Json
) -> None:
    res = h.call(me.cookie, "PUT" if path else "PATCH", f"/api/tests/{uuid4()}{path}", body)
    assert answer(res) == error(400, "invalid_input")


def test_a_test_that_is_not_ready_answers_with_every_reason(h: Harness, me: Teacher) -> None:
    tid = make(h, me.cookie, authoring="pdf", testType="ielts_standard")
    assert save(h, me.cookie, tid, [WORDS]).status == 200
    before = counts(h)
    reasons = ["missing_pdf", "question_gap", "missing_answer", "ielts_shape"]
    assert answer(publish(h, me, tid)) == (409, {"error": "not_ready", "blockers": reasons})
    assert get(h, me, tid, "/readiness") == {"ready": False, "blockers": reasons}
    assert counts(h) == before
    assert get(h, me, tid)["status"] == "draft"


def test_a_refused_publish_leaves_the_key_unapproved(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    h.owner_rows("update tests set test_type = 'ielts_standard' where id = %s", (tid,))
    assert publish(h, me, tid).json == {"error": "not_ready", "blockers": ["ielts_shape"]}
    assert get(h, me, tid, "/key")["approvedAt"] is None


def test_readiness_looks_at_this_test_only(h: Harness, me: Teacher) -> None:
    empty = make(h, me.cookie)
    assert blockers(h, me, empty) == ["no_sections"]
    pdf = make(h, me.cookie, authoring="pdf")
    asset(h, pdf, "key_source")
    assert "missing_pdf" in blockers(h, me, pdf)
    save(h, me.cookie, pdf, [CHOICE | {"answers": ["B"]}], passagePages=[4], questionPages=[5])
    asset(h, pdf, pages=4)
    assert blockers(h, me, pdf) == ["page_out_of_range"]


def test_readiness_reads_the_latest_key_version(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    second_version(h, tid)
    assert blockers(h, me, tid) == []
    h.owner_rows(
        """update keys.answer_key_items set flagged = true where question_number = 1 and version_id =
             (select id from keys.answer_key_versions where test_id = %s and version = 2)""",
        (tid,),
    )
    assert blockers(h, me, tid) == ["unreviewed_answer"]


# ---- details and audit ----


def test_a_change_records_only_what_was_sent(h: Harness, me: Teacher) -> None:
    tid = make(h, me.cookie)
    other = get(h, me, me.other_test)

    def change(**fields: Any) -> tuple[str, Any, Any]:
        assert h.call(me.cookie, "PATCH", f"/api/tests/{tid}", fields).status == 200
        return audit(h, tid)[-1]

    everything = {"title": "New", "sourceType": "other", "testType": "ielts_standard", "durationMinutes": 60}
    was = {k: NEW[k] for k in everything}
    assert audit(h, tid) == [
        ("test.create", None, {k: NEW[k] for k in ("title", "testType", "sourceType", "authoring")})
    ]
    assert change(**everything) == ("test.update", was, everything)
    assert get(h, me, tid) | everything == get(h, me, tid)
    assert change(durationMinutes=90) == ("test.update", {"durationMinutes": 60}, {"durationMinutes": 90})
    # The same value again is recorded too.
    assert change(durationMinutes=90) == ("test.update", {"durationMinutes": 90}, {"durationMinutes": 90})
    assert len(audit(h, tid)) == 4
    assert get(h, me, me.other_test) == other


def test_audit_of_structure_publish_and_archive(h: Harness, me: Teacher) -> None:
    tid = make(h, me.cookie)
    three = {"number": 3, "questionType": "short_answer"}
    four = {"number": 4, "questionType": "short_answer"}
    typed = [q | {"answers": [f"zebra{q['number']}"]} for q in (WORDS, three, four)]
    typed.insert(0, CHOICE | {"answers": ["A"]})
    save(h, me.cookie, tid, typed)
    h.owner_rows(
        """update keys.answer_key_items set reviewed_at = null, reviewed_by = null
           where question_number = 2 and version_id =
             (select id from keys.answer_key_versions where test_id = %s)""",
        (tid,),
    )
    # 4 is gone. 1 and 2 changed, but only 1 had a review to lose. 3 is as it was.
    changed = [CHOICE | {"options": ["blue", "red"]}, WORDS | {"wordLimit": 3}, three | {"prompt": "?"}]
    save(h, me.cookie, tid, changed)
    save(h, me.cookie, tid, [changed[0] | {"answers": ["B"]}, changed[1] | {"answers": []}])
    save(h, me.cookie, tid, [changed[0], changed[1] | {"answers": ["zebra"]}])
    # A changed question loses its review first; the answer sent with it is then reviewed.
    save(h, me.cookie, tid, [CHOICE | {"answers": ["B"], "answerFrom": "typing"}, changed[1]])
    assert blockers(h, me, tid) == []
    assert publish(h, me, tid).status == 200
    assert archive(h, me, tid).status == archive(h, me, tid).status == 200

    def after(questions: int, removed: int, cleared: int, answers: int) -> Json:
        return {
            "sections": 1,
            "questions": questions,
            "keyItemsRemoved": removed,
            "keyReviewsCleared": cleared,
            "answersSet": answers,
        }

    assert audit(h, tid)[1:] == [
        ("test.structure", None, after(4, 0, 0, 4)),
        ("test.structure", None, after(3, 1, 1, 0)),
        ("test.structure", None, after(2, 1, 0, 1)),
        ("test.structure", None, after(2, 0, 0, 1)),
        ("test.structure", None, after(2, 0, 1, 1)),
        ("test.publish", None, {"keyVersion": 1, "questions": 2}),
        ("test.archive", {"status": "published"}, None),
    ]


def test_publish_approves_the_latest_key_version(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    second_version(h, tid)
    assert publish(h, me, tid).status == 200
    versions = h.owner_rows(
        "select version, approved_at, approved_by from keys.answer_key_versions where test_id = %s"
        " order by version",
        (tid,),
    )
    assert [tuple(v.values()) for v in versions] == [(1, None, None), (2, h.now, me.id)]
    assert audit(h, tid)[-1] == ("test.publish", None, {"keyVersion": 2, "questions": 2})
    assert get(h, me, me.other_test, "/key")["approvedAt"] is None


# ---- structure and the draft key ----


def test_saving_the_structure_touches_the_latest_key_of_this_test_only(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    second_version(h, tid)
    old, neighbour = items(h, tid, 1), items(h, me.other_test)
    changed = [CHOICE | {"options": ["blue", "red"]}, WORDS | {"answers": []}]
    assert save(h, me.cookie, tid, changed).status == 200
    assert (items(h, tid, 1), items(h, me.other_test)) == (old, neighbour)
    now = items(h, tid, 2)
    assert (list(now), now[1]["answers"], now[1]["reviewed_at"], now[1]["reviewed_by"]) == (
        [1],
        ["B"],
        None,
        None,
    )
    assert save(h, me.cookie, tid, [WORDS | {"answers": ["fern"]}]).status == 200
    assert (items(h, tid, 1), items(h, me.other_test)) == (old, neighbour)
    assert {n: i["answers"] for n, i in items(h, tid, 2).items()} == {2: ["fern"]}
    assert len(get(h, me, me.other_test)["sections"][0]["questions"]) == 3


def test_questions_are_compared_with_those_of_the_same_test(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    newer = make(h, me.cookie)
    assert save(h, me.cookie, newer, [CHOICE | {"options": ["x"]}, WORDS | {"wordLimit": 5}]).status == 200
    assert save(h, me.cookie, tid, [CHOICE, WORDS]).status == 200
    assert [i["reviewed"] for i in key(h, me, tid).values()] == [True, True]


def test_a_typed_answer_counts_as_reviewed(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    h.owner_rows(
        """update keys.answer_key_items set origin = 'scan', reviewed_at = null, reviewed_by = null,
             flagged = true, note = 'unsure', source_page = 2, source_bbox = '[0, 0, 1, 1]'
           where version_id = (select id from keys.answer_key_versions where test_id = %s)""",
        (tid,),
    )
    [start] = h.owner_rows("select now() as at")
    was = items(h, tid)
    # The answer it already has does not count as typed (#227), unless the page says that it was.
    assert save(h, me.cookie, tid, [CHOICE | {"answers": ["B"]}, WORDS]).status == 200
    assert items(h, tid) == was
    typing = CHOICE | {"answers": ["B"], "answerFrom": "typing"}
    assert save(h, me.cookie, tid, [typing, WORDS]).status == 200
    [end] = h.owner_rows("select now() as at")
    typed, untouched = items(h, tid)[1], items(h, tid)[2]
    # The database clock, not the app's.
    assert start["at"] <= typed["reviewed_at"] <= end["at"]
    assert (typed["reviewed_by"], typed["origin"], typed["flagged"]) == (me.id, "manual", False)
    # The same answer keeps where it was found; the note stays either way.
    assert (typed["source_page"], typed["source_bbox"], typed["note"]) == (2, [0, 0, 1, 1], "unsure")
    assert (untouched["reviewed_at"], untouched["origin"], untouched["flagged"]) == (None, "scan", True)
    assert save(h, me.cookie, tid, [CHOICE | {"answers": ["A"]}, WORDS]).status == 200
    typed = items(h, tid)[1]
    assert (typed["answers"], typed["source_page"], typed["source_bbox"]) == (["A"], None, None)
    assert (typed["reviewed_by"], typed["note"]) == (me.id, "unsure")


def test_an_edited_answer_keeps_its_flag_and_note(h: Harness, me: Teacher) -> None:
    """The key editor stores answers the same way, but does not review them."""
    tid = ready(h, me)
    h.owner_rows(
        """update keys.answer_key_items set flagged = true, note = 'unsure', source_page = 2,
             source_bbox = '[0, 0, 1, 1]'
           where version_id = (select id from keys.answer_key_versions where test_id = %s)""",
        (tid,),
    )
    before = items(h, tid)
    body = {"items": [{"number": 1, "answers": ["B"]}, {"number": 2, "answers": ["fern"]}]}
    assert h.call(me.cookie, "PUT", f"/api/tests/{tid}/key/items", body).status == 200
    after = items(h, tid)
    now = {"corrected_revision": 1}
    assert after[1] == before[1] | now
    lost = dict.fromkeys(("reviewed_at", "reviewed_by", "source_page", "source_bbox"))
    assert after[2] == before[2] | {"answers": ["fern"]} | lost | now


def test_a_key_starts_with_the_first_answer_sent(h: Harness, me: Teacher) -> None:
    tid = make(h, me.cookie)
    versions = "select version, teacher_id from keys.answer_key_versions where test_id = %s"
    assert save(h, me.cookie, tid, [CHOICE, WORDS]).status == 200
    assert h.owner_rows(versions, (tid,)) == []
    # An empty answer is an answer that was sent.
    assert save(h, me.cookie, tid, [CHOICE | {"answers": []}, WORDS]).status == 200
    assert h.owner_rows(versions, (tid,)) == [{"version": 1, "teacher_id": me.id}]
    assert items(h, tid) == {}


def test_answers_of_a_test_read_by_the_worker_are_reviewed_by_its_teacher(h: Harness, me: Teacher) -> None:
    tid = make(h, me.cookie, authoring="pdf")
    job(h, asset(h, tid, approved=True, pages=1), "queued")
    h.owner_rows(
        "update test_assets set has_text_layer = true, storage_key = 'worker' where test_id = %s", (tid,)
    )
    h.owner_rows("update ocr_jobs set state = 'done' where state <> 'done' and asset_id not in"
                 " (select id from test_assets where test_id = %s)", (tid,))  # fmt: skip
    h.store.objects["worker"] = make_pdf(1)
    read = StructureBody.model_validate(
        {"sections": [{"title": "Read", "questions": [CHOICE | {"answers": ["B"]}, WORDS]}]}
    )
    clock = Clock(h.now)
    assert run_once(h.db.app_pool, h.store, FakeProvider(), clock, lambda _: read)
    assert get(h, me, tid)["ocr"]["state"] == "done"
    assert [q["number"] for q in get(h, me, tid)["sections"][0]["questions"]] == [1, 2]
    stored = items(h, tid)
    assert (list(stored), stored[1]["reviewed_by"], stored[1]["origin"]) == ([1], me.id, "manual")
    assert [action for action, *_ in audit(h, tid)] == ["test.create"]  # the worker's write is not recorded


# ---- one transaction, one lock ----


@contextmanager
def broken(h: Harness, table: str, event: str) -> Iterator[None]:
    h.owner_rows(
        "create or replace function public.test_broken() returns trigger language plpgsql as"
        " $$ begin raise exception 'test_broken'; end $$"
    )
    h.owner_rows(f"create trigger test_broken after {event} on {table} execute function public.test_broken()")
    try:
        yield
    finally:
        h.owner_rows(f"drop trigger test_broken on {table}")


@pytest.mark.parametrize(
    ("action", "table", "event"),
    [
        ("create", "audit_log", "insert"),
        ("details", "audit_log", "insert"),
        ("structure", "questions", "insert"),
        ("structure", "keys.answer_key_items", "insert"),
        ("structure", "keys.answer_key_items", "delete"),
        ("structure", "audit_log", "insert"),
        ("publish", "tests", "update"),
        ("publish", "audit_log", "insert"),
        ("archive", "audit_log", "insert"),
    ],
)
def test_when_one_step_fails_nothing_is_written(
    h: Harness, me: Teacher, action: str, table: str, event: str
) -> None:
    tid = ready(h, me)
    if action == "archive":
        assert publish(h, me, tid).status == 200
    new = [CHOICE | {"options": ["blue", "red"]}, {"number": 3, "questionType": "tfng", "answers": ["TRUE"]}]
    method, path, body = {
        "create": ("POST", "", NEW),
        "details": ("PATCH", f"/{tid}", {"title": "Half"}),
        "structure": ("PUT", f"/{tid}/structure", {"sections": [{"title": "Half", "questions": new}]}),
        "publish": ("POST", f"/{tid}/publish", None),
        "archive": ("POST", f"/{tid}/archive", None),
    }[action]

    def stored() -> list[list[Json]]:
        return [h.owner_rows(f"select * from {t} order by 1, 2, 3") for t in TABLES]

    client = TestClient(h.app, raise_server_exceptions=False)
    before = stored()
    with broken(h, table, event):
        res = client.request(method, f"/api/tests{path}", json=body, headers={"cookie": me.cookie})
        assert (res.status_code, res.json()) == error(500, "internal_error")
    assert stored() == before
    assert h.call(me.cookie, method, f"/api/tests{path}", body).status in (200, 201)
    assert stored() != before


@pytest.mark.parametrize("action", ["details", "structure", "publish"])
def test_a_change_waits_and_then_sees_the_published_test(h: Harness, me: Teacher, action: str) -> None:
    tid = ready(h, me)
    send: dict[str, Callable[[], Result]] = {
        "details": lambda: h.call(me.cookie, "PATCH", f"/api/tests/{tid}", {"title": "Late"}),
        "structure": lambda: save(h, me.cookie, tid, []),
        "publish": lambda: publish(h, me, tid),
    }
    res = while_locked(
        h,
        "select 1 from tests where id = %(id)s for update",
        "update tests set status = 'published' where id = %(id)s",
        {"id": tid},
        send[action],
    )
    assert answer(res) == error(409, "test_locked")
    assert (get(h, me, tid)["title"], len(audit(h, tid))) == ("Forest", 2)


def test_publish_checks_the_key_after_it_has_the_lock(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    res = while_locked(
        h,
        "select 1 from tests where id = %(id)s for update",
        """update keys.answer_key_items set flagged = true where version_id =
             (select id from keys.answer_key_versions where test_id = %(id)s)""",
        {"id": tid},
        lambda: publish(h, me, tid),
    )
    assert answer(res) == (409, {"error": "not_ready", "blockers": ["unreviewed_answer"]})


def test_a_structure_is_compared_with_the_one_saved_just_before_it(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    res = while_locked(
        h,
        "select 1 from tests where id = %(id)s for update",
        "update questions set options = '{blue,red}' where test_id = %(id)s and number = 1",
        {"id": tid},
        lambda: save(h, me.cookie, tid, [CHOICE, WORDS]),
    )
    assert res.status == 200
    assert {n: i["reviewed"] for n, i in key(h, me, tid).items()} == {1: False, 2: True}


def test_two_archives_at_once_record_one(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    assert publish(h, me, tid).status == 200
    res = while_locked(
        h,
        "select 1 from tests where id = %(id)s for update",
        "update tests set status = 'archived' where id = %(id)s",
        {"id": tid},
        lambda: archive(h, me, tid),
    )
    assert (res.status, res.json["status"]) == (200, "archived")
    assert "test.archive" not in [action for action, *_ in audit(h, tid)]


def test_reading_a_test_does_not_wait_for_a_change(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    with psycopg.connect(h.db.url) as other:
        # A request that waits for the lock gets it when this connection is cut, which fails the test.
        other.execute("set idle_in_transaction_session_timeout = '5s'")
        other.execute("select 1 from tests where id = %s for update", (tid,))
        for url in ("/api/tests", f"/api/tests/{tid}", f"/api/tests/{tid}/readiness"):
            assert h.call(me.cookie, "GET", url).status == 200


def test_saving_the_structure_locks_nothing_but_the_test(h: Harness, me: Teacher) -> None:
    tid = ready(h, me)
    asset(h, tid)
    with psycopg.connect(h.db.url) as other:
        other.execute("set idle_in_transaction_session_timeout = '5s'")
        for table in ("keys.answer_key_versions", "test_assets"):
            # Writing an answer may still point at the version, but nobody else may lock it.
            other.execute(f"select 1 from {table} where test_id = %s for no key update".encode(), (tid,))
        assert save(h, me.cookie, tid, [CHOICE | {"answers": ["A"]}, WORDS]).status == 200


@contextmanager
def steps(h: Harness) -> Iterator[list[str]]:
    """The writes of the block, in order, once each when repeated in a row."""
    h.owner_rows("create table public.test_steps (id serial, step text)")
    h.owner_rows(
        "create function public.test_step() returns trigger language plpgsql security definer as $$ begin"
        " insert into public.test_steps (step) values (lower(tg_op) || ' ' || tg_table_name);"
        " return null; end $$"
    )
    for table in TABLES:
        h.owner_rows(
            f"create trigger test_step after insert or update or delete on {table}"
            " for each row execute function public.test_step()"
        )
    out: list[str] = []
    try:
        yield out
        for row in h.owner_rows("select step from public.test_steps order by id"):
            if row["step"] not in out[-1:]:
                out.append(row["step"])
    finally:
        h.owner_rows("drop function public.test_step() cascade")
        h.owner_rows("drop table public.test_steps")


def test_the_order_of_the_writes(h: Harness, me: Teacher) -> None:
    tid = make(h, me.cookie)
    three = {"number": 3, "questionType": "short_answer", "answers": ["fern"]}
    first = [CHOICE | {"answers": ["B"]}, WORDS | {"answers": ["moss"]}, three]
    assert save(h, me.cookie, tid, first).status == 200
    with steps(h) as saved:
        # 3 is gone, 1 changed, 1 gets an answer and 2 loses its own.
        changed = [CHOICE | {"options": ["blue", "red"], "answers": ["A"]}, WORDS | {"answers": []}]
        assert save(h, me.cookie, tid, changed).status == 200
    assert saved == [
        "delete sections",
        "delete questions",
        "insert sections",
        "insert questions",
        "update tests",  # a question is gone, so the numbers may mean others now
        "delete answer_key_items",  # 3
        "update answer_key_items",  # 1: review cleared, new answer, reviewed again
        "delete answer_key_items",  # 2
        "insert audit_log",
    ]
    assert save(h, me.cookie, tid, [CHOICE | {"answers": ["B"]}]).status == 200
    with steps(h) as published:
        assert publish(h, me, tid).status == 200
    assert published == ["update answer_key_versions", "update tests", "insert audit_log"]
