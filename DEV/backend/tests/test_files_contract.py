"""What the file API of a test (Đề) promises: which error wins, what is stored and deleted when, audit."""

import asyncio
import hashlib
import io
import json
import logging
import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pypdf
import pypdfium2 as pdfium
import pytest
import test_authoring_contract as authoring
from fakes import make_pdf
from fastapi.testclient import TestClient
from PIL import Image
from test_assignment_contract import answer, error, while_locked
from test_authoring_contract import Json, asset, audit, broken, get, job, make, publish, ready, steps

from conftest import Harness, Result
from npa_api.app import build_app

MB = 1024 * 1024
LIMIT = 30 * MB
PDF = "application/pdf"
TABLES = (
    "tests",
    "test_assets",
    "ocr_jobs",
    "page_texts",
    "keys.answer_key_versions",
    "keys.answer_key_items",
    "audit_log",
)
KINDS = [("pdf", "student_pdf"), ("key-source", "key_source")]


@pytest.fixture(scope="module")
def me(h: Harness) -> authoring.Teacher:
    teacher = h.create_user("fc-a@test.local", "teacher")
    h.create_user("fc-b@test.local", "teacher")
    cookie = h.login("fc-a@test.local")
    # Another test of the same teacher, with both files, a failed job and unreviewed answers.
    other = ready(h, authoring.Teacher(teacher, cookie, "", ""))
    asset(h, other, "key_source")
    job(h, asset(h, other, approved=True), "failed", attempts=3)
    h.owner_rows(
        """update keys.answer_key_items set origin = 'scan', source_page = 1, reviewed_at = null,
             reviewed_by = null"""
    )
    return authoring.Teacher(teacher, cookie, h.login("fc-b@test.local"), other)


class Storage:
    """Records every call to the file store. `during` runs something inside a call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.during: dict[str, Callable[[], object]] = {}


def check_idle(h: Harness) -> None:
    """No request holds a database connection."""
    until = monotonic() + 3
    while (stats := h.db.app_pool.get_stats())["pool_available"] != stats["pool_size"]:
        assert monotonic() < until, "a connection is held"
        sleep(0.01)


def check_worker_thread() -> None:
    with pytest.raises(RuntimeError, match="no running event loop"):
        asyncio.get_running_loop()


@pytest.fixture(autouse=True)
def storage(
    h: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> Iterator[Storage]:
    """In every test here: no connection is held during storage calls, they do not block the event loop,
    temp files are gone afterwards and no storage key was logged."""
    record = Storage()

    def watch(name: str) -> None:
        real = getattr(h.store, name)

        def call(key: str, *args: Any) -> Any:
            record.calls.append((name, key))
            check_worker_thread()
            check_idle(h)
            if name in record.during:
                record.during[name]()
            return real(key, *args)

        monkeypatch.setattr(h.store, name, call)

    for name in ("put", "get", "delete", "signed_url"):
        watch(name)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    caplog.set_level(logging.DEBUG)
    yield record
    assert list(tmp_path.iterdir()) == []
    assert not [key for _, key in record.calls if key in caplog.text]


@pytest.fixture
def bare(h: Harness) -> TestClient:
    """The same API without file storage."""
    app = build_app(
        pool=h.db.app_pool,
        mailer=h,
        public_url="http://app.test",
        secure_cookies=False,
        now=lambda: h.now,
        rate_limit=False,
    )
    return TestClient(app)


def boom() -> None:
    raise RuntimeError("storage is down")


def put(
    h: Harness, cookie: str, tid: str, path: str = "pdf", data: bytes | None = None, media: str = PDF
) -> Result:
    client = TestClient(h.app, raise_server_exceptions=False)
    headers = {"content-type": media, "cookie": cookie}
    res = client.put(f"/api/tests/{tid}/{path}", content=data or make_pdf(), headers=headers)
    return Result(res.status_code, res.json(), res.headers)


def send(
    app: Any, cookie: str, url: str, headers: dict[str, str], receive: Callable[[int], Json]
) -> tuple[tuple[int, Any], int]:
    """Calls the app directly. Returns its answer and how often it read the body."""
    reads = 0
    status, body = 0, b""

    async def on_receive() -> Json:
        nonlocal reads
        reads += 1
        return receive(reads)

    async def on_send(message: Json) -> None:
        nonlocal status, body
        status = message.get("status", status)
        body += message.get("body", b"")

    path, _, query = url.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "headers": [(k.encode(), v.encode()) for k, v in {**headers, "cookie": cookie}.items()],
        "client": ("1.2.3.4", 1),
        "server": ("test", 80),
        "scheme": "http",
    }
    asyncio.run(app(scope, on_receive, on_send))
    return (status, json.loads(body)), reads


def assets(h: Harness, tid: str) -> dict[str, Json]:
    rows = h.owner_rows("select * from test_assets where test_id = %s", (tid,))
    return {r["kind"]: r for r in rows}


def jobs(h: Harness, asset_id: UUID) -> list[Json]:
    return h.owner_rows("select * from ocr_jobs where asset_id = %s order by created_at", (asset_id,))


def everything(h: Harness) -> list[list[Json]]:
    return [h.owner_rows(f"select * from {t} order by 1, 2, 3") for t in TABLES]


def set_status(h: Harness, tid: str, status: str) -> None:
    h.owner_rows("update tests set status = %s where id = %s", (status, tid))


# ---- upload: answer, rows and audit ----


@pytest.mark.parametrize(("path", "kind"), KINDS)
def test_an_upload_answers_and_stores_the_file(
    h: Harness, me: authoring.Teacher, storage: Storage, path: str, kind: str
) -> None:
    tid = make(h, me.cookie)
    data = make_pdf(3)
    res = put(h, me.cookie, tid, path, data, "Application/PDF; charset=binary")
    assert answer(res) == (200, {"kind": kind, "pageCount": 3, "hasTextLayer": True, "byteSize": len(data)})
    assert list(res.json) == ["kind", "pageCount", "hasTextLayer", "byteSize"]
    row = assets(h, tid)[kind]
    [(call, key)] = storage.calls
    assert (call, h.store.objects[key]) == ("put", data)
    assert key.startswith(f"tests/{tid}/") and key.endswith(".pdf")
    UUID(key.removeprefix(f"tests/{tid}/").removesuffix(".pdf"))
    sha = hashlib.sha256(data).hexdigest()
    assert row | {"id": 0, "created_at": 0} == {
        "id": 0,
        "test_id": UUID(tid),
        "teacher_id": me.id,
        "kind": kind,
        "storage_key": key,
        "sha256": sha,
        "byte_size": len(data),
        "page_count": 3,
        "has_text_layer": True,
        "created_at": 0,
        "ocr_approved_at": None,
        "ocr_approved_by": None,
    }
    assert jobs(h, row["id"]) == []
    after = {"kind": kind, "size": len(data), "pageCount": 3}
    if kind == "student_pdf":
        after["sha256"] = sha
    assert audit(h, tid)[1:] == [("test.asset_upload", None, after)]


@pytest.mark.parametrize("process", ["true", "1", "false"])
def test_only_a_student_pdf_sent_with_process_is_approved_and_queued(
    h: Harness, me: authoring.Teacher, process: str
) -> None:
    tid = make(h, me.cookie)
    for path, kind in KINDS:
        assert put(h, me.cookie, tid, f"{path}?process={process}", make_pdf(2, None)).status == 200
        row = assets(h, tid)[kind]
        approved = kind == "student_pdf" and process != "false"
        permission = (h.now, me.id) if approved else (None, None)
        assert (row["ocr_approved_at"], row["ocr_approved_by"]) == permission
        queued = [(j["teacher_id"], j["state"], j["attempts"]) for j in jobs(h, row["id"])]
        assert queued == ([(me.id, "queued", 0)] if approved else [])
        _, _, after = audit(h, tid)[-1]
        assert after.get("ocrApproved") is (True if approved else None)
        assert ("ocrApproved" in after, "sha256" in after) == (approved, kind == "student_pdf")
    # The permission is for this one file.
    before = [assets(h, tid)["key_source"], assets(h, me.other_test)["key_source"]]
    assert put(h, me.cookie, tid, f"pdf?process={process}").status == 200
    assert [assets(h, tid)["key_source"], assets(h, me.other_test)["key_source"]] == before
    assert [row["ocr_approved_at"] for row in before] == [None, None]


@pytest.mark.parametrize(("path", "kind"), KINDS)
def test_a_new_file_replaces_only_the_old_one_and_loses_its_approval(
    h: Harness, me: authoring.Teacher, storage: Storage, path: str, kind: str
) -> None:
    tid = make(h, me.cookie)
    for each, _ in KINDS:
        assert put(h, me.cookie, tid, f"{each}?process=true").status == 200
    old = assets(h, tid)
    h.owner_rows(
        """insert into page_texts (asset_id, teacher_id, page, text)
           select id, teacher_id, 1, 'read' from test_assets where test_id = %s""",
        (tid,),
    )
    neighbours = assets(h, me.other_test)
    storage.calls.clear()
    seen: list[list[str]] = []
    # Another connection already sees the new file when the old one is deleted: the change is committed.
    storage.during["delete"] = lambda: seen.append([assets(h, tid)[kind]["storage_key"]])
    assert put(h, me.cookie, tid, path, make_pdf(2)).status == 200
    new = assets(h, tid)
    [(first, stored), last] = storage.calls
    assert (first, last) == ("put", ("delete", old[kind]["storage_key"]))
    assert seen == [[stored]] and new[kind]["storage_key"] == stored
    assert old[kind]["storage_key"] not in h.store.objects and stored in h.store.objects
    assert new[kind]["id"] != old[kind]["id"]
    assert (new[kind]["ocr_approved_at"], jobs(h, new[kind]["id"])) == (None, [])
    assert h.owner_rows("select 1 from page_texts where asset_id = %s", (new[kind]["id"],)) == []
    assert jobs(h, old[kind]["id"]) == []
    [untouched] = {"student_pdf", "key_source"} - {kind}
    assert new[untouched] == old[untouched]
    assert assets(h, me.other_test) == neighbours


BOX = "[0.1, 0.1, 0.2, 0.2]"
# number: origin, reviewed, flagged, page, box, and whether it is flagged after a new key file
ANSWERS: dict[int, tuple[str, bool, bool, int | None, str | None, bool]] = {
    1: ("scan", False, False, 1, BOX, True),
    2: ("text_layer", False, False, None, None, True),
    3: ("import", False, False, None, None, True),
    4: ("manual", False, False, 1, BOX, False),
    5: ("manual", False, False, None, BOX, False),
    6: ("manual", False, True, 1, None, True),
    7: ("scan", True, False, 1, BOX, False),
    8: ("text_layer", True, True, 1, None, True),
    9: ("manual", False, False, None, None, False),
    10: ("scan", False, True, 1, BOX, True),
}


def add_answers(h: Harness, tid: str, version: int, *, approved: bool = False) -> None:
    [created] = h.owner_rows(
        """insert into keys.answer_key_versions (test_id, teacher_id, version)
           select id, teacher_id, %s from tests where id = %s returning id, teacher_id""",
        (version, tid),
    )
    for number, (origin, reviewed, flagged, page, box, _) in ANSWERS.items():
        h.owner_rows(
            """insert into keys.answer_key_items (version_id, teacher_id, question_number, answers, origin,
                 flagged, source_page, source_bbox, reviewed_at, reviewed_by, note)
               values (%s, %s, %s, '{A}', %s, %s, %s, %s, case when %s then now() end,
                 case when %s then %s::uuid end, 'kept')""",
            (created["id"], created["teacher_id"], number, origin, flagged, page, box, reviewed, reviewed,
             created["teacher_id"]),
        )  # fmt: skip
    if approved:
        h.owner_rows(
            """update keys.answer_key_versions set approved_at = now(), approved_by = teacher_id
               where id = %s""",
            (created["id"],),
        )


def test_a_new_key_file_drops_regions_and_flags_what_the_old_file_said(
    h: Harness, me: authoring.Teacher
) -> None:
    tid = make(h, me.cookie)
    add_answers(h, tid, 1, approved=True)
    add_answers(h, tid, 2)
    old, draft = authoring.items(h, tid, 1), authoring.items(h, tid, 2)
    assert put(h, me.cookie, tid, "pdf").status == 200
    assert authoring.items(h, tid, 2) == draft
    assert put(h, me.cookie, tid, "key-source").status == 200
    assert authoring.items(h, tid, 2) == {
        n: item | {"source_page": None, "source_bbox": None, "flagged": ANSWERS[n][-1]}
        for n, item in draft.items()
    }
    assert authoring.items(h, tid, 1) == old
    neighbour = authoring.items(h, me.other_test).values()
    assert [(i["source_page"], i["flagged"]) for i in neighbour] == [(1, False), (1, False)]


# ---- upload: which error wins ----


def test_which_error_wins_on_upload(
    h: Harness, me: authoring.Teacher, storage: Storage, bare: TestClient
) -> None:
    """Each request fails the named check and the ones after it."""
    draft, done = make(h, me.cookie), make(h, me.cookie)
    set_status(h, done, "published")
    storage.during["put"] = boom
    before = everything(h)

    def garbage(_: int) -> Json:
        return {"type": "http.request", "body": b"x" * MB, "more_body": True}

    def short(_: int) -> Json:
        return {"type": "http.request", "body": b"MZ garbage", "more_body": False}

    huge = str(LIMIT + 1)
    text, pdf = {"content-type": "text/plain"}, {"content-type": PDF}
    for path, _ in KINDS:

        def upload(
            app: Any, cookie: str, tid: str, headers: dict[str, str], receive: Any, path: str = path
        ) -> tuple[tuple[int, Any], int]:
            return send(app, cookie, f"/api/tests/{tid}/{path}", headers, receive)

        oversize = {"content-length": huge}
        no_store = bare.app
        assert upload(no_store, me.stranger, done, text | oversize, garbage) == (error(404, "not_found"), 0)
        assert upload(no_store, me.cookie, done, text | oversize, garbage) == (error(409, "test_locked"), 0)
        assert upload(no_store, me.cookie, draft, text | oversize, garbage) == (
            error(503, "storage_unavailable"),
            0,
        )
        assert upload(h.app, me.cookie, draft, text | oversize, garbage) == (error(415, "not_pdf"), 0)
        assert upload(h.app, me.cookie, draft, oversize, garbage) == (error(415, "not_pdf"), 0)
        assert upload(h.app, me.cookie, draft, pdf | oversize, garbage) == (error(413, "file_too_large"), 0)
        for declared in ({}, {"content-length": "5"}, {"content-length": "many"}):
            # Stopped at the first chunk over the limit.
            res = upload(h.app, me.cookie, draft, pdf | declared, garbage)
            assert res == (error(413, "file_too_large"), 31)
        assert upload(h.app, me.cookie, draft, pdf, short) == (error(422, "not_pdf"), 1)
    image = send(h.app, me.cookie, f"/api/tests/{draft}/key-source", {"content-type": "image/png"}, short)
    assert image == (error(422, "corrupt_image"), 1)
    assert storage.calls == []
    assert everything(h) == before


def test_a_file_of_exactly_the_limit_is_read_to_the_end(h: Harness, me: authoring.Teacher) -> None:
    url = f"/api/tests/{make(h, me.cookie)}/pdf"
    headers = {"content-type": PDF, "content-length": str(LIMIT)}

    def receive(read: int) -> Json:
        return {"type": "http.request", "body": b"0" * MB, "more_body": read < 30}

    assert send(h.app, me.cookie, url, headers, receive) == (error(422, "not_pdf"), 30)


def test_a_bad_process_value_is_refused_before_the_test_is_looked_up(
    h: Harness, me: authoring.Teacher
) -> None:
    assert answer(put(h, me.cookie, str(uuid4()), "pdf?process=maybe")) == error(400, "invalid_input")


def test_an_image_that_grows_over_the_limit_is_refused(
    h: Harness, me: authoring.Teacher, storage: Storage
) -> None:
    """Black and white noise packs into one bit per pixel as PNG, but not as JPEG."""
    noise = Image.effect_noise((6000, 6000), 200).convert("1")
    out = io.BytesIO()
    noise.save(out, "PNG", compress_level=1)
    assert len(out.getvalue()) < LIMIT
    tid = make(h, me.cookie)
    res = put(h, me.cookie, tid, "key-source", out.getvalue(), "image/png")
    assert answer(res) == error(413, "file_too_large")
    assert (storage.calls, assets(h, tid)) == ([], {})


def tree(kids: bytes, count: int, *extra: bytes) -> bytes:
    """A PDF whose root page list is `kids`. Object 4 is a real page."""
    page = make_pdf(1)
    root = b"/Kids [%s] /Count %d" % (kids, count)
    head = page[: page.index(b"xref\n")].replace(b"/Kids [4 0 R] /Count 1", root)
    objects = b"".join(b"%d 0 obj\n%s\nendobj\n" % (6 + i, body) for i, body in enumerate(extra))
    # No cross-reference table: both readers rebuild it by scanning.
    return head + objects + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n0\n%%%%EOF\n" % (6 + len(extra))


INLINE = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (make_pdf(100), (200, None)),
        (tree(b"4 0 R", 1), (200, None)),
        (tree(b"4 0 R " + INLINE, 2), (200, None)),
        (make_pdf(0), (422, "corrupt_pdf")),
        (
            tree(
                b"4 0 R " + b" ".join(b"%d 0 R" % (6 + i) for i in range(5000)),
                1,
                *[b"<< /Type /Pages /Parent 2 0 R /Kids [] /Count 0 >>"] * 5000,
            ),
            (422, "corrupt_pdf"),
        ),
    ],
    ids=["100-pages", "rebuilt", "inline-page", "no-pages", "too-many-nodes"],
)
def test_page_trees(h: Harness, me: authoring.Teacher, data: bytes, expected: tuple[int, str | None]) -> None:
    res = put(h, me.cookie, make(h, me.cookie), "pdf", data)
    assert (res.status, res.json.get("error")) == expected


@pytest.mark.parametrize("reader", ["structure", "text", "count"])
def test_a_reader_that_gives_up_means_a_corrupt_file(
    h: Harness, me: authoring.Teacher, monkeypatch: pytest.MonkeyPatch, reader: str
) -> None:
    def fail(*_: Any, **__: Any) -> Any:
        raise ValueError("bad") if reader == "structure" else pdfium.PdfiumError("bad")

    if reader == "structure":
        monkeypatch.setattr(pypdf, "PdfReader", fail)
    elif reader == "count":
        monkeypatch.setattr(pdfium.PdfDocument, "__len__", lambda _: 0)
    else:
        monkeypatch.setattr(pdfium.PdfPage, "get_textpage", fail)
    assert answer(put(h, me.cookie, make(h, me.cookie))) == error(422, "corrupt_pdf")


# ---- upload: storage and the database failing ----


def test_a_file_that_cannot_be_stored_changes_nothing(
    h: Harness, me: authoring.Teacher, storage: Storage
) -> None:
    tid = make(h, me.cookie)
    for path, _ in KINDS:
        assert put(h, me.cookie, tid, path).status == 200
    before, objects = everything(h), dict(h.store.objects)
    storage.calls.clear()
    storage.during["put"] = boom
    for path, _ in KINDS:
        assert answer(put(h, me.cookie, tid, path)) == error(503, "storage_unavailable")
    # The file that failed is not deleted either.
    assert [name for name, _ in storage.calls] == ["put", "put"]
    assert (everything(h), h.store.objects) == (before, objects)


@pytest.mark.parametrize("delete_fails", [False, True])
@pytest.mark.parametrize(("path", "kind"), KINDS)
def test_a_test_published_while_its_file_was_stored_keeps_the_old_file(
    h: Harness, me: authoring.Teacher, storage: Storage, path: str, kind: str, delete_fails: bool
) -> None:
    tid = make(h, me.cookie)
    assert put(h, me.cookie, tid, path).status == 200
    old, records = assets(h, tid), audit(h, tid)
    storage.calls.clear()
    storage.during["put"] = lambda: set_status(h, tid, "published")
    if delete_fails:
        storage.during["delete"] = boom
    assert answer(put(h, me.cookie, tid, path)) == error(409, "test_locked")
    [(first, new), second] = storage.calls
    assert (first, second) == ("put", ("delete", new))
    assert (new in h.store.objects, old[kind]["storage_key"] in h.store.objects) == (delete_fails, True)
    assert (assets(h, tid), audit(h, tid)) == (old, records)


def test_a_test_deleted_while_its_file_was_stored_is_not_found(
    h: Harness, me: authoring.Teacher, storage: Storage
) -> None:
    tid = make(h, me.cookie)
    storage.during["put"] = lambda: h.owner_rows("delete from tests where id = %s", (tid,))
    assert answer(put(h, me.cookie, tid)) == error(404, "not_found")
    [(first, new), second] = storage.calls
    assert (first, second) == ("put", ("delete", new))


@contextmanager
def broken_commit(h: Harness, table: str) -> Iterator[None]:
    """Every statement works, but the transaction cannot be committed."""
    h.owner_rows(
        "create or replace function public.test_broken() returns trigger language plpgsql as"
        " $$ begin raise exception 'test_broken'; end $$"
    )
    h.owner_rows(
        f"create constraint trigger test_broken after insert on {table} deferrable initially deferred"
        " for each row execute function public.test_broken()"
    )
    try:
        yield
    finally:
        h.owner_rows(f"drop trigger test_broken on {table}")


@pytest.mark.parametrize(
    ("path", "table", "event"),
    [
        ("pdf?process=true", "test_assets", "delete"),
        ("pdf?process=true", "test_assets", "insert"),
        ("pdf?process=true", "test_assets", "update"),
        ("pdf?process=true", "ocr_jobs", "insert"),
        ("pdf?process=true", "audit_log", "insert"),
        ("pdf?process=true", "test_assets", "commit"),
        ("key-source", "keys.answer_key_items", "update"),
        ("key-source", "audit_log", "insert"),
        ("key-source", "audit_log", "commit"),
    ],
)
def test_when_the_database_fails_the_new_file_is_deleted_and_the_old_one_stays(
    h: Harness, me: authoring.Teacher, storage: Storage, path: str, table: str, event: str
) -> None:
    tid = make(h, me.cookie)
    add_answers(h, tid, 1)
    assert put(h, me.cookie, tid, path).status == 200
    before, objects = everything(h), dict(h.store.objects)
    storage.calls.clear()
    with broken_commit(h, table) if event == "commit" else broken(h, table, event):
        assert answer(put(h, me.cookie, tid, path)) == error(500, "internal_error")
    [(first, new), second] = storage.calls
    assert (first, second) == ("put", ("delete", new))
    assert (everything(h), h.store.objects) == (before, objects)
    assert put(h, me.cookie, tid, path).status == 200


@pytest.mark.parametrize(("path", "kind"), KINDS)
def test_a_file_that_cannot_be_deleted_is_only_logged(
    h: Harness,
    me: authoring.Teacher,
    storage: Storage,
    caplog: pytest.LogCaptureFixture,
    path: str,
    kind: str,
) -> None:
    tid = make(h, me.cookie)
    assert put(h, me.cookie, tid, path).status == 200
    storage.during["delete"] = boom
    assert put(h, me.cookie, tid, path, make_pdf(2)).status == 200
    assert assets(h, tid)[kind]["page_count"] == 2
    [record] = [r for r in caplog.records if r.name == "npa.files"]
    assert record.levelname == "WARNING"
    assert record.getMessage() == f"Object cleanup failed for test {tid} ({kind}): RuntimeError"


def test_a_client_that_goes_away_leaves_nothing_behind(
    h: Harness, me: authoring.Teacher, storage: Storage
) -> None:
    tid = make(h, me.cookie)

    def receive(read: int) -> Json:
        if read == 1:
            return {"type": "http.request", "body": b"%PDF-", "more_body": True}
        return {"type": "http.disconnect"}

    with pytest.raises(Exception) as caught:
        send(h.app, me.cookie, f"/api/tests/{tid}/pdf", {"content-type": PDF}, receive)
    assert type(caught.value).__name__ == "ClientDisconnect"
    assert (storage.calls, assets(h, tid)) == ([], {})


def test_no_connection_is_held_while_a_file_is_received_and_read(
    h: Harness, me: authoring.Teacher, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    def watch(owner: Any, name: str) -> None:
        real = getattr(owner, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            check_idle(h)
            check_worker_thread()
            seen.append(name)
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, call)

    out = io.BytesIO()
    Image.new("RGB", (40, 20)).save(out, "PNG")
    watch(Image, "open")
    watch(pdfium, "PdfDocument")

    def receive(_: int) -> Json:
        check_idle(h)
        seen.append("receive")
        return {"type": "http.request", "body": out.getvalue(), "more_body": False}

    url = f"/api/tests/{make(h, me.cookie)}/key-source"
    (status, _), _ = send(h.app, me.cookie, url, {"content-type": "image/png"}, receive)
    assert (status, seen) == (200, ["receive", "open", "PdfDocument"])


# ---- locks and the order of writes ----


@contextmanager
def lock_held(
    h: Harness, lock: str, tid: str, free: Sequence[str], taken: Sequence[str] = ()
) -> Iterator[None]:
    """Holds a lock until the block's request waits for it. By then the request must have locked `taken`
    and must not have locked `free`."""
    problems: list[str] = []
    other = psycopg.connect(h.db.url)
    other.execute(lock.encode(), {"id": tid})

    def locked(query: str) -> bool:
        with psycopg.connect(h.db.url) as probe:
            try:
                probe.execute(f"{query} for update nowait".encode(), {"id": tid})
            except psycopg.errors.LockNotAvailable:
                return True
        return False

    def release() -> None:
        until = monotonic() + 10
        while not h.owner_rows(
            "select 1 from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'"
        ):
            if monotonic() > until:
                problems.append("the request did not wait")
                break
            sleep(0.01)
        problems.extend(f"locked too early: {q}" for q in free if locked(q))
        problems.extend(f"not locked yet: {q}" for q in taken if not locked(q))
        other.rollback()
        other.close()

    thread = threading.Thread(target=release)
    thread.start()
    yield
    thread.join(20)
    assert problems == []


TEST_ROW = "select 1 from tests where id = %(id)s"
ASSET_ROW = "select 1 from test_assets where test_id = %(id)s and kind = 'student_pdf'"
JOB_ROW = """select 1 from ocr_jobs where asset_id =
               (select id from test_assets where test_id = %(id)s and kind = 'student_pdf')"""


def test_an_upload_locks_the_test_then_the_file_then_its_job(
    h: Harness, me: authoring.Teacher, storage: Storage
) -> None:
    tid = make(h, me.cookie)
    assert put(h, me.cookie, tid, "pdf?process=true").status == 200
    with lock_held(h, f"{TEST_ROW} for update", tid, free=[ASSET_ROW, JOB_ROW]):
        assert put(h, me.cookie, tid, "pdf?process=true").status == 200
    with lock_held(h, f"{JOB_ROW} for update", tid, free=[], taken=[TEST_ROW, ASSET_ROW]):
        assert put(h, me.cookie, tid, "pdf?process=true").status == 200
    # The second transaction takes the same locks in the same order.
    held: list[Any] = []

    def hold() -> None:
        held.append(lock_held(h, f"{TEST_ROW} for update", tid, free=[ASSET_ROW, JOB_ROW]))
        held[0].__enter__()

    storage.during["put"] = hold
    assert put(h, me.cookie, tid).status == 200
    held[0].__exit__(None, None, None)


@pytest.mark.parametrize(("path", "kind"), KINDS)
def test_an_upload_waits_and_then_sees_the_published_test(
    h: Harness, me: authoring.Teacher, storage: Storage, path: str, kind: str
) -> None:
    tid = make(h, me.cookie)
    res = while_locked(
        h,
        f"{TEST_ROW} for update",
        "update tests set status = 'published' where id = %(id)s",
        {"id": tid},
        lambda: put(h, me.cookie, tid, path),
    )
    assert answer(res) == error(409, "test_locked")
    assert storage.calls == []


def test_the_order_of_the_writes(
    h: Harness, me: authoring.Teacher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(authoring, "TABLES", TABLES)
    tid = make(h, me.cookie)
    add_answers(h, tid, 1)
    for path, _ in KINDS:
        assert put(h, me.cookie, tid, f"{path}?process=true").status == 200
    with steps(h) as student:
        assert put(h, me.cookie, tid, "pdf?process=true").status == 200
    assert student == [
        "delete test_assets",
        "delete ocr_jobs",
        "insert test_assets",
        "update test_assets",
        "insert ocr_jobs",
        "insert audit_log",
    ]
    with steps(h) as key:
        assert put(h, me.cookie, tid, "key-source").status == 200
    assert key == [
        "delete test_assets",
        "insert test_assets",
        "update answer_key_items",
        "insert audit_log",
    ]


# ---- signed URLs ----


def link(h: Harness, me: authoring.Teacher, tid: str, path: str = "key-source-url") -> Result:
    return h.call(me.cookie, "GET", f"/api/tests/{tid}/{path}")


@pytest.mark.parametrize(("path", "kind"), KINDS)
def test_a_link_opens_the_file_of_its_kind_for_five_minutes(
    h: Harness, me: authoring.Teacher, storage: Storage, path: str, kind: str
) -> None:
    tid = make(h, me.cookie)
    for each, _ in KINDS:
        assert put(h, me.cookie, tid, each).status == 200
    key = assets(h, tid)[kind]["storage_key"]
    storage.calls.clear()
    before = everything(h)
    with psycopg.connect(h.db.url) as other:
        # Opening a file does not wait for a change of the test.
        other.execute("set idle_in_transaction_session_timeout = '5s'")
        other.execute("select 1 from tests where id = %s for update", (tid,))
        res = link(h, me, tid, f"{path}-url")
    assert storage.calls == [("signed_url", key)]
    assert answer(res) == (200, {"url": h.store.signed_url(key, 300), "expiresIn": 300})
    assert list(res.json) == ["url", "expiresIn"]
    assert res.headers["cache-control"] == "no-store"
    assert everything(h) == before


@pytest.mark.parametrize("status", ["published", "archived"])
def test_files_of_a_finished_test_can_still_be_opened(h: Harness, me: authoring.Teacher, status: str) -> None:
    tid = make(h, me.cookie)
    for path, _ in KINDS:
        assert put(h, me.cookie, tid, path).status == 200
    set_status(h, tid, status)
    assert [link(h, me, tid, f"{path}-url").status for path, _ in KINDS] == [200, 200]


def test_which_error_wins_on_a_link(
    h: Harness, me: authoring.Teacher, storage: Storage, bare: TestClient
) -> None:
    """Each request fails the named check and the ones after it."""
    tid = make(h, me.cookie)
    stale = f"revision={uuid4()}"
    storage.during["signed_url"] = boom

    def without_store(cookie: str, path: str) -> tuple[int, Any]:
        res = bare.get(f"/api/tests/{tid}/{path}", headers={"cookie": cookie})
        return res.status_code, res.json()

    for path in (f"key-source-url?{stale}", "pdf-url"):
        assert without_store(me.stranger, path) == error(404, "not_found")
        assert without_store(me.cookie, path) == error(503, "storage_unavailable")
        assert answer(link(h, me, tid, path)) == error(404, "not_found")
    assert answer(link(h, me, str(uuid4()), "key-source-url?revision=x")) == error(400, "invalid_input")
    for path, _ in KINDS:
        assert put(h, me.cookie, tid, path).status == 200
    storage.calls.clear()
    assert answer(link(h, me, tid, f"key-source-url?{stale}")) == error(409, "key_source_changed")
    assert storage.calls == []
    revision = assets(h, tid)["key_source"]["id"]
    for path in (f"key-source-url?revision={revision}", "key-source-url", f"pdf-url?{stale}"):
        res = link(h, me, tid, path)
        assert answer(res) == error(503, "storage_unavailable")
        assert "cache-control" not in res.headers
    assert [name for name, _ in storage.calls] == ["signed_url"] * 3


# ---- reading the PDF again ----


def retry(h: Harness, me: authoring.Teacher, tid: str) -> Result:
    return h.call(me.cookie, "POST", f"/api/tests/{tid}/ocr")


def test_a_failed_reading_is_queued_again_as_a_new_job(h: Harness, me: authoring.Teacher) -> None:
    tid = make(h, me.cookie)
    job(h, asset(h, tid, "key_source", approved=True), "failed", attempts=3)
    pdf = asset(h, tid, approved=True)
    job(h, pdf, "failed", attempts=3, age=1)
    job(h, pdf, "done", attempts=1, age=20)
    kept, [_, failed] = jobs(h, assets(h, tid)["key_source"]["id"]), jobs(h, pdf)
    neighbours = [jobs(h, a["id"]) for a in assets(h, me.other_test).values()]
    before = assets(h, tid)
    res = retry(h, me, tid)
    assert answer(res) == (200, {"state": "queued", "errorCode": None})
    assert list(res.json) == ["state", "errorCode"]
    [done, new] = jobs(h, pdf)
    assert done["state"] == "done"
    assert new["id"] != failed["id"]
    assert (new["teacher_id"], new["state"], new["attempts"], new["error_code"]) == (me.id, "queued", 0, None)
    assert jobs(h, assets(h, tid)["key_source"]["id"]) == kept
    assert [jobs(h, a["id"]) for a in assets(h, me.other_test).values()] == neighbours
    assert assets(h, tid) == before
    assert audit(h, tid)[1:] == [("test.ocr_retry", None, None)]


def test_which_error_wins_on_a_retry(h: Harness, me: authoring.Teacher) -> None:
    tid = make(h, me.cookie)
    job(h, asset(h, tid, "key_source", approved=True), "failed", attempts=3)
    set_status(h, tid, "archived")
    before = everything(h)
    assert answer(h.call(me.stranger, "POST", f"/api/tests/{tid}/ocr")) == error(404, "not_found")
    assert answer(retry(h, me, tid)) == error(409, "test_locked")
    assert everything(h) == before
    set_status(h, tid, "published")  # only an archived test is closed for this
    assert answer(retry(h, me, tid)) == error(404, "not_found")
    pdf = asset(h, tid)
    job(h, pdf, "failed", attempts=3, age=9)
    before = everything(h)
    assert answer(retry(h, me, tid)) == error(409, "ocr_not_retryable")  # not approved
    assert everything(h) == before
    h.owner_rows(
        "update test_assets set ocr_approved_at = now(), ocr_approved_by = teacher_id where id = %s", (pdf,)
    )
    job(h, pdf, "done", attempts=1)
    before = everything(h)
    assert answer(retry(h, me, tid)) == error(409, "ocr_not_retryable")  # the latest one did not fail
    assert everything(h) == before
    h.owner_rows("delete from ocr_jobs where asset_id = %s and state = 'done'", (pdf,))
    assert retry(h, me, tid).status == 200
    h.owner_rows("delete from ocr_jobs where asset_id = %s", (pdf,))
    assert answer(retry(h, me, tid)) == error(409, "ocr_not_retryable")  # no job


def test_a_retry_needs_no_storage(h: Harness, me: authoring.Teacher, bare: TestClient) -> None:
    tid = make(h, me.cookie)
    job(h, asset(h, tid, approved=True), "failed", attempts=3)
    assert bare.post(f"/api/tests/{tid}/ocr", headers={"cookie": me.cookie}).status_code == 200


@pytest.mark.parametrize(("table", "event"), [("ocr_jobs", "insert"), ("audit_log", "insert")])
def test_a_retry_that_fails_halfway_keeps_the_failed_job(
    h: Harness, me: authoring.Teacher, table: str, event: str
) -> None:
    tid = make(h, me.cookie)
    job(h, asset(h, tid, approved=True), "failed", attempts=3)
    before = everything(h)
    client = TestClient(h.app, raise_server_exceptions=False)
    with broken(h, table, event):
        assert client.post(f"/api/tests/{tid}/ocr", headers={"cookie": me.cookie}).status_code == 500
    assert everything(h) == before


def test_a_retry_locks_the_test_and_then_the_job(h: Harness, me: authoring.Teacher) -> None:
    tid = make(h, me.cookie)
    pdf = asset(h, tid, approved=True)
    job(h, pdf, "failed", attempts=3)
    with lock_held(h, f"{TEST_ROW} for update", tid, free=[JOB_ROW]):
        assert retry(h, me, tid).status == 200
    h.owner_rows("update ocr_jobs set state = 'failed' where asset_id = %s", (pdf,))
    res = while_locked(
        h,
        f"{JOB_ROW} for update",
        f"update ocr_jobs set state = 'running' where asset_id = '{pdf}'",
        {"id": tid},
        lambda: retry(h, me, tid),
    )
    assert answer(res) == error(409, "ocr_not_retryable")
    assert [j["state"] for j in jobs(h, pdf)] == ["running"]


def test_a_published_test_keeps_its_files(h: Harness, me: authoring.Teacher) -> None:
    tid = ready(h, me)
    for path, _ in KINDS:
        assert put(h, me.cookie, tid, path).status == 200
    assert publish(h, me, tid).status == 200
    before = assets(h, tid)
    for path, _ in KINDS:
        assert answer(put(h, me.cookie, tid, path)) == error(409, "test_locked")
    assert assets(h, tid) == before
    assert get(h, me, tid)["studentPdf"] == {"pageCount": 1, "hasTextLayer": True}
