"""What `npa-worker` promises about money, paid text and the teacher's work.

The database is real and everything outside it is fake. `Outside` stands in for the pool, the file store, the
OCR provider and the question parser, and notes every step in order.
"""

import json
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from fakes import make_pdf
from test_authoring_contract import Json, asset, broken, items, make, save
from test_explain_db import call, typed_test
from test_ocr_worker import Clock

from conftest import Harness
from npa_api import worker
from npa_api.authoring.application.structure import StructureBody
from npa_api.authoring.domain.key_import import KeyLine
from npa_api.authoring.domain.ocr import OcrError, OcrLine, OcrPage
from npa_api.authoring.infrastructure.mineru import MAX_SCAN_PAGES, MineruOcrProvider
from npa_api.shared.infrastructure.db import open_pool
from npa_api.testing import url_for
from npa_api.tutoring.application.ports import LlmError

SECRET = "https://result.example.test/x?signature=sig-value invented-text"
TRUE_FALSE = [{"number": n, "questionType": "tfng", "prompt": f"Q{n}"} for n in (1, 2)]
PARSED = StructureBody.model_validate(
    {"sections": [{"title": "By AI", "passagePages": [1], "questionPages": [2], "questions": TRUE_FALSE}]},
    strict=False,
)
# The tables whose order matters here. How questions and keys are written is pinned in their own tests.
TRACED = {"tests", "test_assets", "ocr_jobs", "page_texts", "questions", "keys.answer_key_items"}


class Killed(BaseException):
    """The process dies. Not an `Exception`, so no handler of the worker runs."""


def step_of(query: Any) -> str | None:
    text = " ".join(str(query).split())
    words = text.split(" ")
    if words[:3] == ["set", "local", "role"]:
        return words[3]
    for name in ("app.ocr_claim", "app.ocr_finish"):
        if name in text:
            return name
    if words[0] not in ("select", "insert", "update", "delete"):
        return None
    pairs = zip(words, words[1:], strict=False)
    table = next((w for before, w in pairs if before in ("from", "into", "update")), "")
    verb = "lock" if text.endswith("for update") else {"select": "read"}.get(words[0], words[0])
    return f"{verb} {table}" if table in TRACED else None


class SpyCursor:
    def __init__(self, inner: Any, note: Callable[[Any], None]) -> None:
        self.inner, self.note = inner, note

    def execute(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        self.note(query)
        return self.inner.execute(query, *args, **kwargs)

    def executemany(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        self.note(query)
        return self.inner.executemany(query, *args, **kwargs)

    def __enter__(self) -> "SpyCursor":
        return self

    def __exit__(self, *_: object) -> None:
        self.inner.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def scanned(*texts: str) -> list[OcrPage]:
    return [
        OcrPage(n, text, [OcrLine(line, None, 0.99) for line in text.split("\n")])
        for n, text in enumerate(texts, 1)
    ]


class Outside:
    """`events` holds each step, once when repeated in a row. A step outside the database is noted when it is
    done, so `ocr` means: read. `during[step]` runs once, while that step is going on."""

    def __init__(self, h: Harness, result: Any = None) -> None:
        self.h = h
        self.pool = h.db.app_pool
        self.clock = Clock(h.now)
        self.result = scanned("one", "two") if result is None else result
        self.fails: dict[str, Exception] = {}
        self.during: dict[str, Callable[[], object]] = {}
        self.events: list[str] = []
        self.kill_after = 0
        self.connected = False
        self.readings = 0
        self.parsed: list[list[tuple[int, str]]] = []

    def note(self, step: str) -> None:
        if step not in self.events[-1:]:
            self.events.append(step)
            if len(self.events) == self.kill_after:
                raise Killed
        if work := self.during.pop(step, None):
            work()

    def slow(self, step: str) -> None:
        """The pool is shared, so nothing slow may hold a connection."""
        assert not self.connected, f"{step} holds a connection"
        self.note(step)
        if err := self.fails.get(step):
            raise err

    def sql(self, query: Any) -> None:
        if step := step_of(query):
            self.note(step)

    # The pool.

    @contextmanager
    def connection(self) -> Iterator[Any]:
        assert not self.connected, "a second connection"
        self.connected = True
        try:
            with self.pool.connection() as conn:
                real = conn.cursor
                conn.cursor = lambda *a, **k: SpyCursor(real(*a, **k), self.sql)
                try:
                    self.note("connect")
                    yield conn
                finally:
                    del conn.cursor
        finally:
            self.connected = False
        self.note("commit")

    # The file store, the OCR provider and the parser.

    def get(self, key: str, path: Path) -> None:
        self.h.store.get(key, path)
        self.slow("download")

    def read(self, path: Path) -> list[OcrPage]:
        assert path.read_bytes().startswith(b"%PDF")
        self.readings += 1
        self.slow("ocr")
        pages: list[OcrPage] = self.result
        return pages

    def parse(self, rows: list[tuple[int, str]]) -> StructureBody:
        self.parsed.append(rows)
        self.slow("parse")
        return PARSED

    def once(self, parser: bool = True, *, mineru: bool = True) -> bool:
        parse = self.parse if parser else None
        return worker.run_once(self, self, self if mineru else None, self.clock, parser=parse)


@dataclass(frozen=True)
class Seed:
    """A test with one queued job."""

    h: Harness
    test_id: str
    asset_id: UUID
    parser: bool = True

    def rows(self) -> list[list[Json]]:
        """Everything the worker could write for this test."""
        return [
            self.h.owner_rows(sql, (self.test_id,))
            for sql in (
                "select * from tests where id = %s",
                """select j.* from ocr_jobs j join test_assets a on a.id = j.asset_id
                   where a.test_id = %s order by j.created_at, j.id""",
                """select p.* from page_texts p join test_assets a on a.id = p.asset_id
                   where a.test_id = %s order by p.asset_id, p.page""",
                "select * from sections where test_id = %s order by position",
                "select * from questions where test_id = %s order by number",
                "select * from keys.answer_key_versions where test_id = %s order by version",
                """select i.* from keys.answer_key_items i join keys.answer_key_versions v
                   on v.id = i.version_id where v.test_id = %s order by v.version, i.question_number""",
                "select * from audit_log where entity_id = %s::text order by id",
            )
        ]

    @property
    def job(self) -> Json:
        [row] = self.rows()[1]
        return row

    @property
    def settled(self) -> tuple[Any, ...]:
        """State, attempts, code, seconds until the next try, and whether it has an end time."""
        j = self.job
        wait = j["lease_until"] and (j["lease_until"] - self.h.now).total_seconds()
        return j["state"], j["attempts"], j["error_code"], wait, j["finished_at"] is not None

    @property
    def texts(self) -> list[tuple[int, str]]:
        return [(r["page"], r["text"]) for r in self.rows()[2]]

    @property
    def questions(self) -> list[int]:
        return [r["number"] for r in self.rows()[4]]

    @property
    def answers(self) -> dict[int, list[str]]:
        return {n: i["answers"] for n, i in items(self.h, self.test_id).items()}

    def become(self, status: str) -> None:
        self.h.owner_rows("update tests set status = %s where id = %s", (status, self.test_id))

    def add_text(self, *pages: tuple[int, str]) -> None:
        for number, text in pages:
            self.h.owner_rows(
                """insert into page_texts (asset_id, teacher_id, page, text)
                   select id, teacher_id, %s, %s from test_assets where id = %s""",
                (number, text, self.asset_id),
            )


def queue(h: Harness, asset_id: UUID, state: str = "queued", attempts: int = 0) -> None:
    h.owner_rows(
        """insert into ocr_jobs (asset_id, teacher_id, state, attempts, lease_until)
           select id, teacher_id, %s, %s, case when %s <> 'queued' then timestamptz '2027-01-01' end
           from test_assets where id = %s""",
        (state, attempts, state, asset_id),
    )


def stored_file(h: Harness, tid: str, kind: str, pages: int, layer: bool, data: bytes) -> UUID:
    asset_id = asset(h, tid, kind, approved=True)
    storage_key = f"tests/{tid}/{uuid4()}.pdf"
    h.owner_rows(
        "update test_assets set storage_key = %s, page_count = %s, has_text_layer = %s where id = %s",
        (storage_key, pages, layer, asset_id),
    )
    h.store.objects[storage_key] = data
    return asset_id


# The worker always has a parser today; without one it stores the text only.
KINDS = ("scan", "text layer", "key", "without a parser")


def seed(h: Harness, cookie: str, kind: str, *, pages: int | None = None, data: bytes | None = None) -> Seed:
    tid = make(h, cookie)
    if kind == "key":
        assert save(h, cookie, tid, TRUE_FALSE).status == 200
    count = 1 if kind == "key" else 2
    asset_kind = "key_source" if kind == "key" else "student_pdf"
    layer = kind == "text layer"
    data = data or make_pdf(count, "Zorbs live in caves" if layer else None)
    asset_id = stored_file(h, tid, asset_kind, pages or count, layer, data)
    queue(h, asset_id)
    return Seed(h, tid, asset_id, parser=kind != "without a parser")


def outside(h: Harness, kind: str, **more: Any) -> Outside:
    return Outside(h, **({"result": scanned("1. TRUE\n2. FALSE")} if kind == "key" else {}) | more)


@pytest.fixture(scope="module")
def other(h: Harness) -> Seed:
    """Another test of the same teacher: both files, each with a finished and a running job."""
    h.create_user("wk-a@test.local", "teacher")
    cookie = h.login("wk-a@test.local")
    tid = make(h, cookie)
    assert save(h, cookie, tid, [q | {"answers": ["TRUE"]} for q in TRUE_FALSE]).status == 200
    key = stored_file(h, tid, "key_source", 2, False, b"")
    file = stored_file(h, tid, "student_pdf", 2, False, b"")
    for asset_id in (key, file):
        queue(h, asset_id, "running", 1)
        queue(h, asset_id, "done", 1)
    result = Seed(h, tid, file)
    result.add_text((1, "other one"), (2, "other two"))
    result.become("published")
    return result


@pytest.fixture
def cookie(h: Harness, other: Seed) -> Iterator[str]:
    """The teacher. Whatever the worker does for one test, it never touches the other one."""
    h.owner_rows(
        "delete from ocr_jobs where asset_id not in (select id from test_assets where test_id = %s)",
        (other.test_id,),
    )
    before = other.rows()
    yield h.login("wk-a@test.local")
    assert other.rows() == before


# ---- transactions, connections and roles ----

CLAIM = ["connect", "app.ocr_claim", "commit"]
TEACHER = ["connect", "npa_teacher"]
READ = [*TEACHER, "read test_assets", "commit"]
SAVED_TEXT = [*TEACHER, "read page_texts", "commit"]
SCAN = ["download", "ocr"]
SAVE_TEXT = [*TEACHER, "lock ocr_jobs", "delete page_texts", "insert page_texts", "commit"]
STORE_TEXT = [
    *[*TEACHER, "lock tests", "update ocr_jobs", "delete page_texts", "insert page_texts"],
    "read questions",
]
STORE = [*STORE_TEXT, "insert questions", "commit"]
ONE_ANSWER = ["insert keys.answer_key_items", "update keys.answer_key_items"]
STORE_KEY = [
    *[*TEACHER, "lock tests", "update ocr_jobs", "read questions"],
    *["update tests", *ONE_ANSWER, *ONE_ANSWER, "commit"],
]
SETTLE = ["connect", "app.ocr_finish", "commit"]

STEPS = {
    "scan": [*CLAIM, *READ, *SAVED_TEXT, *SCAN, *SAVE_TEXT, "parse", *STORE],
    "text layer": [*CLAIM, *READ, *SAVED_TEXT, "download", *SAVE_TEXT, "parse", *STORE],
    "key": [*CLAIM, *READ, *SCAN, *STORE_KEY],
    "without a parser": [*CLAIM, *READ, *SCAN, *STORE_TEXT, "commit"],
}


@pytest.mark.parametrize("kind", KINDS)
def test_steps_of_a_job(h: Harness, cookie: str, kind: str) -> None:
    """Also: one connection at a time, and none during a download, a reading or a call (see `Outside`)."""
    s, out = seed(h, cookie, kind), outside(h, kind)
    assert out.once(s.parser) is True
    assert out.events == STEPS[kind]
    assert (s.job["state"], s.job["error_code"], s.job["lease_until"]) == ("done", None, None)
    assert s.job["finished_at"] == out.clock.at
    if kind == "key":
        assert (s.texts, s.answers) == ([], {1: ["TRUE"], 2: ["FALSE"]})  # never kept as page text
    else:
        assert s.answers == {}
        assert s.questions == ([1, 2] if s.parser else [])
        zorbs = [(1, "Zorbs live in caves"), (2, "Zorbs live in caves")]
        assert s.texts == (zorbs if kind == "text layer" else [(1, "one"), (2, "two")])
    assert out.once(s.parser) is False


def test_steps_of_a_try_that_fails_and_of_the_next_one(h: Harness, cookie: str) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    out.fails["parse"] = OcrError("parse_failed")
    assert out.once()
    assert out.events == [*CLAIM, *READ, *SAVED_TEXT, *SCAN, *SAVE_TEXT, "parse", *SETTLE]
    assert (s.texts, s.questions) == ([(1, "one"), (2, "two")], [])
    out.fails.clear()
    out.events.clear()
    out.clock.at += timedelta(seconds=60)
    assert out.once()
    assert out.events == [*CLAIM, *READ, *SAVED_TEXT, *SAVE_TEXT, "parse", *STORE]  # not read again
    assert (s.job["state"], s.questions) == ("done", [1, 2])


# ---- a worker that dies ----


def unsaved(step: str, steps: list[str]) -> set[int]:
    """How many steps were done when `step` was, and so on up to the last one before the next commit."""
    at = steps.index(step)
    return set(range(at + 1, steps.index("commit", at) + 1))


@pytest.mark.parametrize("kind", KINDS)
def test_a_worker_that_dies_after_any_step(h: Harness, cookie: str, kind: str) -> None:
    """The next worker finishes the job. It reads the file again only when the text was not saved yet, and
    pays for the questions again only when those were not."""
    steps = STEPS[kind]
    reads_again: set[int] = set()
    parses_again: set[int] = set()
    for count in range(1, len(steps) + 1):
        s, out = seed(h, cookie, kind), outside(h, kind)
        out.kill_after = count
        with pytest.raises(Killed):
            out.once(s.parser)
        assert out.events == steps[:count]
        out.kill_after = 0
        if s.job["state"] == "running":
            assert out.once(s.parser) is False  # still leased
        out.clock.at += timedelta(minutes=15, seconds=1)
        assert out.once(s.parser) is (count < len(steps))
        assert (s.job["state"], s.job["error_code"]) == ("done", None)
        assert s.questions == ([] if kind == "without a parser" else [1, 2])
        assert s.answers == ({1: ["TRUE"], 2: ["FALSE"]} if kind == "key" else {})
        assert len(s.texts) == (0 if kind == "key" else 2)
        assert out.readings <= 2 and len(out.parsed) <= 2
        if out.readings == 2:
            reads_again.add(count)
        if len(out.parsed) == 2:
            parses_again.add(count)
    assert reads_again == (set() if kind == "text layer" else unsaved("ocr", steps))
    assert parses_again == (unsaved("parse", steps) if "parse" in steps else set())


def test_a_worker_that_dies_after_a_failure_leaves_the_job_to_the_next(h: Harness, cookie: str) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    out.fails["ocr"] = OcrError("provider_error")

    def die() -> None:
        raise Killed

    out.during["app.ocr_finish"] = die
    with pytest.raises(Killed):
        out.once()
    assert (s.job["state"], s.job["attempts"], s.job["error_code"]) == ("running", 1, None)
    out.fails.clear()
    out.clock.at += timedelta(minutes=15, seconds=1)
    assert out.once()
    assert (s.job["state"], out.readings) == ("done", 2)


def test_an_error_while_settling_leaves_run_once(h: Harness, cookie: str) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    out.fails["download"] = RuntimeError("x")

    def fail() -> None:
        raise RuntimeError("database gone")

    out.during["app.ocr_finish"] = fail
    with pytest.raises(RuntimeError, match="database gone"):
        out.once()
    assert (s.job["state"], s.job["attempts"]) == ("running", 1)


def cut_connections(h: Harness) -> None:
    """The network between the worker and the database is gone, for every connection it has."""
    h.owner_rows(
        """select pg_terminate_backend(pid, 5000) from pg_stat_activity
           where datname = current_database() and usename = 'npa_app'"""
    )


def look_until(done: Callable[[], bool], out: Outside) -> None:
    """`run_loop` does the same: an error of the database is logged, and the worker looks again."""
    for _ in range(10):
        if done():
            return
        with suppress(psycopg.OperationalError):
            out.once()
    raise AssertionError("the worker did not come back")


def test_connections_cut_between_two_jobs_cost_no_try(h: Harness, cookie: str) -> None:
    out = Outside(h)
    assert out.once() is False  # an open connection waits in the pool
    s = seed(h, cookie, "scan")
    cut_connections(h)
    look_until(lambda: s.job["state"] == "done", out)
    assert (s.job["attempts"], s.questions, out.readings) == (1, [1, 2], 1)


@pytest.mark.parametrize("step", ["ocr", "parse", "insert page_texts", "insert questions"])
def test_a_job_whose_connections_were_cut_is_done_again_and_only_once(
    h: Harness, cookie: str, step: str
) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    out.during[step] = lambda: cut_connections(h)
    with suppress(psycopg.OperationalError):
        out.once()
    assert s.job["state"] in ("queued", "running") and s.job["attempts"] == 1 and s.questions == []
    out.clock.at += timedelta(minutes=15, seconds=1)  # a job that could not be given back waits this long
    look_until(lambda: s.job["state"] == "done", out)
    assert (s.job["attempts"], s.questions, s.texts) == (2, [1, 2], [(1, "one"), (2, "two")])


def test_connections_cut_in_all_three_tries_end_in_a_failure_that_can_be_retried(
    h: Harness, cookie: str
) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    for _ in range(3):
        out.during["parse"] = lambda: cut_connections(h)
        look_until(lambda: "parse" not in out.during, out)
        out.clock.at += timedelta(minutes=15, seconds=1)
    look_until(lambda: s.job["state"] == "failed", out)
    assert s.questions == [] and s.job["attempts"] == 3
    assert h.call(cookie, "POST", f"/api/tests/{s.test_id}/ocr").status == 200
    look_until(lambda: s.job["state"] == "done", out)
    assert s.questions == [1, 2]


# ---- two workers ----


def test_two_workers_at_once_read_and_pay_once(h: Harness, cookie: str) -> None:
    s = seed(h, cookie, "scan")
    workers = [Outside(h), Outside(h)]
    ready = threading.Barrier(2)
    took: list[bool] = []

    def work(out: Outside) -> None:
        out.during["app.ocr_claim"] = lambda: ready.wait(10)
        took.append(out.once())

    threads = [threading.Thread(target=work, args=(out,)) for out in workers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(took) == [False, True]
    assert sum(out.readings for out in workers) == 1
    assert sum(len(out.parsed) for out in workers) == 1
    assert (s.job["state"], s.job["attempts"], s.questions) == ("done", 1, [1, 2])


def newer_claim(s: Seed) -> None:
    """The lease ran out and another worker has the job."""
    s.h.owner_rows(
        "update ocr_jobs set attempts = attempts + 1 where asset_id = %s",
        (s.asset_id,),
    )
    s.h.owner_rows("delete from page_texts where asset_id = %s", (s.asset_id,))
    s.add_text((1, "newer"))


def no_longer_running(s: Seed) -> None:
    """The same attempt, settled by something else."""
    newer_claim(s)
    s.h.owner_rows(
        "update ocr_jobs set attempts = attempts - 1, state = 'failed', error_code = 'elsewhere',"
        " lease_until = null where asset_id = %s",
        (s.asset_id,),
    )


def replaced_file(s: Seed) -> None:
    [old] = s.h.owner_rows("delete from test_assets where id = %s returning kind", (s.asset_id,))
    new = stored_file(s.h, s.test_id, old["kind"], 1, False, make_pdf(1, None))
    queue(s.h, new, "running", 1)
    Seed(s.h, s.test_id, new).add_text((1, "of the new file"))


def deleted_test(s: Seed) -> None:
    s.h.owner_rows("delete from tests where id = %s", (s.test_id,))


@pytest.mark.parametrize("change", [newer_claim, no_longer_running, replaced_file, deleted_test])
@pytest.mark.parametrize(
    ("kind", "during", "more", "status"),
    [
        ("scan", "read test_assets", {}, "archived"),  # would mark the job `test_locked`
        ("key", "read test_assets", {}, "published"),
        ("scan", "download", {"fails": OcrError("storage_error")}, None),  # would settle the job
        ("scan", "ocr", {"fails": OcrError("provider_error")}, None),
        ("scan", "ocr", {"result": scanned("one")}, None),
        ("scan", "ocr", {}, None),  # would save the page text
        ("text layer", "download", {}, None),
        ("scan", "parse", {}, None),  # would store the questions
        ("without a parser", "ocr", {}, None),
        ("key", "ocr", {}, None),  # would store the answers
        ("key", "ocr", {}, "published"),
    ],
)
def test_a_worker_that_lost_the_job_writes_reads_and_pays_nothing(
    h: Harness,
    cookie: str,
    kind: str,
    during: str,
    more: dict[str, Any],
    status: str | None,
    change: Callable[[Seed], None],
) -> None:
    s = seed(h, cookie, kind)
    out = outside(h, kind, **{k: v for k, v in more.items() if k != "fails"})
    if "fails" in more:
        out.fails[during] = more["fails"]
    left: list[Any] = []

    def lose() -> None:
        change(s)
        if status and change is not deleted_test:
            s.become(status)
        left.extend([s.rows(), out.readings, len(out.parsed)])

    out.during[during] = lose
    assert out.once(s.parser) is True
    assert [s.rows(), out.readings, len(out.parsed)] == left


# ---- tests that leave draft ----


@pytest.mark.parametrize(
    ("kind", "status"), [("scan", "archived"), ("key", "published"), ("key", "archived")]
)
def test_a_locked_test_fails_for_good_before_the_file_is_read(
    h: Harness, cookie: str, caplog: pytest.LogCaptureFixture, kind: str, status: str
) -> None:
    s, out = seed(h, cookie, kind), outside(h, kind)
    out.during["commit"] = lambda: s.become(status)  # right after the claim
    with caplog.at_level(logging.DEBUG, logger="npa"):
        assert out.once()
    assert out.events == [*CLAIM, *TEACHER, "read test_assets", "update ocr_jobs", "commit"]
    assert s.settled == ("failed", 1, "test_locked", None, True)
    assert s.job["finished_at"] == out.clock.at
    assert caplog.records == []
    out.clock.at += timedelta(days=1)
    assert out.once() is False


@pytest.mark.parametrize("status", ["published", "archived"])
def test_a_key_scan_of_a_test_locked_meanwhile_fails_for_good(h: Harness, cookie: str, status: str) -> None:
    s, out = seed(h, cookie, "key"), outside(h, "key")
    out.during["ocr"] = lambda: s.become(status)
    assert out.once()
    assert out.events[-5:] == [*TEACHER, "lock tests", "update ocr_jobs", "commit"]
    assert s.settled == ("failed", 1, "test_locked", None, True)
    assert s.job["finished_at"] == out.clock.at
    assert s.answers == {}
    out.clock.at += timedelta(days=1)
    assert out.once() is False
    assert out.readings == 1


@pytest.mark.parametrize(
    ("during", "status"),
    [
        ("read test_assets", "published"),
        ("ocr", "published"),
        ("ocr", "archived"),
        ("parse", "published"),
        ("parse", "archived"),
    ],
)
def test_a_test_locked_meanwhile_keeps_its_page_text_and_gets_no_questions(
    h: Harness, cookie: str, during: str, status: str
) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    out.during[during] = lambda: s.become(status)
    assert out.once()
    assert (s.job["state"], s.texts, s.questions) == ("done", [(1, "one"), (2, "two")], [])
    assert len(out.parsed) == 1


def test_questions_the_teacher_wrote_meanwhile_stay(h: Harness, cookie: str) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    mine = [{"number": 7, "questionType": "short_answer", "prompt": "Mine", "answers": ["moss"]}]
    out.during["parse"] = lambda: save(h, cookie, s.test_id, mine)
    assert out.once()
    assert (s.job["state"], len(s.texts), s.questions, s.answers) == ("done", 2, [7], {7: ["moss"]})


# ---- what stays when something fails ----


@pytest.mark.parametrize(
    ("step", "error", "code"),
    [
        ("download", RuntimeError(SECRET), "storage_error"),
        ("ocr", OcrError("provider_timeout"), "provider_timeout"),
        ("ocr", RuntimeError(SECRET), "provider_error"),
        ("ocr", OcrError("bad_result"), "bad_result"),
        ("parse", OcrError("auth_failed"), "auth_failed"),
        ("parse", OcrError("parse_failed"), "parse_failed"),
        ("parse", RuntimeError(SECRET), "provider_error"),
    ],
)
def test_a_failed_step_is_retried_and_logged_by_code_only(
    h: Harness,
    cookie: str,
    caplog: pytest.LogCaptureFixture,
    step: str,
    error: Exception,
    code: str,
) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    out.fails[step] = error
    with caplog.at_level(logging.DEBUG):
        assert out.once()
    assert s.settled == ("queued", 1, code, 60, False)
    assert (len(s.texts), s.questions) == (2 if step == "parse" else 0, [])
    ours = [r for r in caplog.records if r.name.startswith("npa")]
    assert [(r.name, r.levelname, r.getMessage(), r.exc_info) for r in ours] == [
        ("npa.ocr", "WARNING", f"OCR job {s.job['id']}: {code}", None)
    ]
    assert "sig-value" not in caplog.text and "invented-text" not in caplog.text
    readings = out.readings
    out.fails.clear()
    out.clock.at += timedelta(seconds=60)
    assert out.once()
    assert (s.job["state"], s.job["error_code"], s.questions) == ("done", None, [1, 2])
    assert out.readings == readings + (step != "parse")


@pytest.mark.parametrize(
    ("kind", "table", "event", "texts"),
    [
        ("scan", "page_texts", "insert", 0),
        ("scan", "questions", "insert", 2),
        ("scan", "sections", "delete", 2),
        ("without a parser", "page_texts", "insert", 0),
        ("key", "keys.answer_key_items", "insert", 0),
    ],
)
def test_a_result_is_stored_whole_or_not_at_all(
    h: Harness, cookie: str, tmp_path: Path, kind: str, table: str, event: str, texts: int
) -> None:
    """Also: the job is not `done` then, and the next try of the same worker does not read the file again."""
    s, out = seed(h, cookie, kind), Outside(h)
    provider = mineru(tmp_path, "result", *(["1. TRUE\n2. FALSE"] if kind == "key" else []))
    asked = s.questions
    with broken(h, table, event):
        assert read_once(h, provider, out, s.parser)
    assert s.settled == ("queued", 1, "provider_error", 60, False)
    assert (len(s.texts), s.questions, s.rows()[5]) == (texts, asked, [])
    out.clock.at += timedelta(seconds=60)
    assert read_once(h, provider, out, s.parser)
    assert (s.job["state"], readings(tmp_path)) == ("done", 1)


# ---- retry and time ----

RETRIES = [
    # Try, code, the state after it, seconds until the next one.
    (1, "provider_error", "queued", 60),
    (2, "provider_error", "queued", 300),
    (3, "provider_error", "failed", None),
    (1, "quota_exceeded", "queued", 3600),
    (2, "quota_exceeded", "queued", 3600),
    (3, "quota_exceeded", "failed", None),
]


@pytest.mark.parametrize(("attempt", "code", "state", "wait"), RETRIES)
def test_ocr_retry_times(
    h: Harness, cookie: str, attempt: int, code: Any, state: str, wait: int | None
) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    h.owner_rows("update ocr_jobs set attempts = %s where asset_id = %s", (attempt - 1, s.asset_id))
    out.fails["ocr"] = OcrError(code)
    out.during["ocr"] = lambda: out.clock.sleep(100)  # counted from the failure, not from the claim
    assert out.once()
    assert s.settled == (state, attempt, code, wait and wait + 100, state == "failed")
    assert s.job["finished_at"] == (out.clock.at if state == "failed" else None)
    out.clock.at += timedelta(seconds=(wait or 86400) - 1)
    assert out.once() is False
    out.clock.at += timedelta(seconds=1)
    assert out.once() is (state == "queued")


@pytest.mark.parametrize(("attempt", "code", "state", "wait"), [*RETRIES, (1, "rate_limited", "queued", 60)])
def test_explanation_retry_times(
    h: Harness, caplog: pytest.LogCaptureFixture, attempt: int, code: Any, state: str, wait: int | None
) -> None:
    question = [{"number": 1, "questionType": "short_answer", "prompt": "Name it", "options": []}]
    key = [{"number": 1, "answers": ["x"]}]
    _, tid, _ = typed_test(h, f"wk-{uuid4().hex[:8]}@test.local", question, key)
    call(h, "select app.explain_enqueue(%s)", tid)
    h.owner_rows("update explain_jobs set attempts = %s where test_id = %s", (attempt - 1, tid))
    clock = Clock(h.now)

    def llm(prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        clock.sleep(100)
        raise LlmError(code)

    with caplog.at_level(logging.DEBUG):
        assert worker.explain_once(h.db.app_pool, llm, clock) is True
    [job] = h.owner_rows("select * from explain_jobs where test_id = %s", (tid,))
    h.owner_rows("delete from explain_jobs")
    assert (job["state"], job["attempts"], job["error_code"]) == (state, attempt, code)
    assert job["lease_until"] == (clock.at + timedelta(seconds=wait) if wait else None)
    assert job["finished_at"] == (clock.at if state == "failed" else None)
    ours = [(r.name, r.getMessage()) for r in caplog.records if r.name.startswith("npa")]
    assert ours == [("npa.explain", f"explain job {job['id']}: {code}")]


@pytest.mark.parametrize("kind", KINDS)
def test_the_lease_and_the_end_time(h: Harness, cookie: str, kind: str) -> None:
    s, out = seed(h, cookie, kind), outside(h, kind)
    leases: list[Any] = []

    def look() -> None:
        leases.append(s.job["lease_until"])
        out.clock.sleep(100)

    out.during["download"] = look
    # The time is read before the parser runs, so the end time is the start of that call.
    out.during["parse"] = lambda: out.clock.sleep(1000)
    assert out.once(s.parser)
    assert leases == [h.now + timedelta(minutes=15)]
    assert s.job["finished_at"] == h.now + timedelta(seconds=100)


# ---- reading the file ----


def test_saved_text_is_used_only_when_no_page_is_missing(h: Harness, cookie: str) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    s.add_text((2, "kept two"))
    assert out.once()
    assert (out.readings, out.parsed) == (1, [[(1, "one"), (2, "two")]])
    s, out = seed(h, cookie, "scan"), Outside(h)
    s.add_text((2, "kept two"), (1, "kept one"))
    assert out.once()
    assert (out.readings, out.parsed) == (0, [[(1, "kept one"), (2, "kept two")]])


def test_a_file_without_a_page_count_is_never_a_finished_scan(h: Harness, cookie: str) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h, scanned("one"))
    h.owner_rows("update test_assets set page_count = null where id = %s", (s.asset_id,))
    assert out.once()
    assert (s.settled[:3], out.readings, out.parsed) == (("queued", 1, "bad_result"), 1, [])


def test_the_parser_gets_the_pages_in_the_order_of_the_provider(h: Harness, cookie: str) -> None:
    one, two = scanned("a\x00b", "two")
    s, out = seed(h, cookie, "scan"), Outside(h, [two, one])
    assert out.once()
    assert out.parsed == [[(2, "two"), (1, "ab")]]
    assert s.texts == [(1, "ab"), (2, "two")]


@pytest.mark.parametrize("pages", [1, 3])
def test_text_layer_pages_are_counted_by_the_stored_page_count(h: Harness, cookie: str, pages: int) -> None:
    seed(h, cookie, "text layer", pages=pages)  # the PDF itself has 2
    out = Outside(h)
    assert out.once()
    zorbs = "Zorbs live in caves"
    assert out.parsed == [[(1, zorbs), (2, zorbs), (3, "")][:pages]]
    assert out.readings == 0


def test_text_layer_lines_are_joined_and_cleaned(
    h: Harness, cookie: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = [KeyLine("a\x00b", 1, None, None), KeyLine("c", 1, None, None), KeyLine("d", None, None, None)]
    monkeypatch.setattr(worker, "pdf_lines", lambda path: lines)
    seed(h, cookie, "text layer")
    out = Outside(h)
    assert out.once()
    assert out.parsed == [[(1, "ab\nc"), (2, "")]]


def test_a_text_layer_that_cannot_be_read_is_never_sent_to_ocr(h: Harness, cookie: str) -> None:
    s, out = seed(h, cookie, "text layer", data=b"%PDF-1.4 broken"), Outside(h)
    assert out.once()
    assert s.settled == ("queued", 1, "bad_result", 60, False)
    out.fails["download"] = RuntimeError(SECRET)
    out.clock.at += timedelta(seconds=60)
    assert out.once()
    assert s.settled == ("queued", 2, "storage_error", 360, False)
    assert (out.readings, out.parsed) == (0, [])


@pytest.mark.parametrize(("kind", "parser"), [("key", True), ("text layer", False)])
def test_only_a_student_file_with_a_parser_is_read_here(
    h: Harness, cookie: str, kind: str, parser: bool
) -> None:
    s, out = seed(h, cookie, kind), outside(h, kind)
    h.owner_rows("update test_assets set has_text_layer = true where id = %s", (s.asset_id,))
    assert out.once(parser)
    assert (s.job["state"], out.readings, out.parsed) == ("done", 1, [])


# ---- answers from a key file ----


def test_key_lines_are_read_in_page_order_and_cleaned(h: Harness, cookie: str) -> None:
    pages = scanned("1. TR\x00UE", "1. FALSE\n2. FALSE")
    s, out = seed(h, cookie, "key", pages=2), Outside(h, pages[::-1])
    assert out.once()
    assert s.answers == {1: ["TRUE"], 2: ["FALSE"]}  # the first of a repeated number wins
    stored = items(h, s.test_id).values()
    assert [(i["origin"], i["flagged"], i["source_page"], i["reviewed_at"]) for i in stored] == [
        ("scan", True, 1, None),
        ("scan", False, 2, None),
    ]


def test_a_key_line_that_cannot_be_stored_is_a_bad_result(h: Harness, cookie: str) -> None:
    page = OcrPage(1, "1. TRUE", [OcrLine("1. \ud800", None, 0.99)])
    s, out = seed(h, cookie, "key"), Outside(h, [page])
    assert out.once()
    assert s.settled == ("queued", 1, "bad_result", 60, False)
    assert s.answers == {}


@pytest.mark.parametrize(
    ("typed", "text", "code", "answers"),
    [
        (None, "Answers", "no_answers_found", {}),
        (None, "99. TRUE", "no_answers_found", {}),  # the test has no such question
        (None, "1.", None, {}),  # a number without an answer is worth a look
        (None, "1. maybe", None, {1: ["maybe"]}),
        ("FALSE", "1. TRUE", None, {1: ["FALSE"]}),  # what the teacher typed stays
    ],
)
def test_a_key_scan_without_answers_fails_for_good(
    h: Harness, cookie: str, typed: str | None, text: str, code: str | None, answers: dict[int, list[str]]
) -> None:
    s, out = seed(h, cookie, "key"), Outside(h, scanned(text))
    if typed:
        questions = [TRUE_FALSE[0] | {"answers": [typed]}, TRUE_FALSE[1]]
        assert save(h, cookie, s.test_id, questions).status == 200
    assert out.once()
    assert s.settled == ("failed" if code else "done", 1, code, None, True)
    assert s.job["finished_at"] == out.clock.at
    assert s.answers == answers
    out.clock.at += timedelta(days=1)
    assert out.once() is False
    assert out.readings == 1


# ---- the process ----


def test_the_command_starts_the_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in worker.REQUIRED:
        monkeypatch.setenv(name, "")
    [script] = entry_points(group="console_scripts", name="npa-worker")
    with pytest.raises(SystemExit) as caught:
        script.load()()
    assert caught.value.code == (
        "Missing required setting: DATABASE_URL, S3_ENDPOINT, S3_PUBLIC_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY,"
        " S3_SECRET_KEY, GEMINI_API_KEY"
    )


@pytest.fixture
def signals_restored() -> Iterator[None]:
    previous = {name: signal.getsignal(name) for name in (signal.SIGTERM, signal.SIGINT)}
    yield
    for name, handler in previous.items():
        signal.signal(name, handler)


@pytest.mark.usefixtures("signals_restored")
@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_both_stop_signals_stop_the_loop(number: signal.Signals) -> None:
    stop = threading.Event()
    worker.install_stop_handlers(stop)
    os.kill(os.getpid(), number)
    assert stop.wait(5)


@pytest.fixture
def network(
    h: Harness, monkeypatch: pytest.MonkeyPatch, signals_restored: None
) -> Iterator[list[httpx.Request]]:
    """The settings `main` needs, the throwaway database, a fake reader and a fake network. Gives the requests
    sent. The reader is stopped by a signal while it reads.

    A worker that nothing stops is stopped after 45 seconds, so a broken one fails its test, not hangs."""
    monkeypatch.setenv("DATABASE_URL", url_for(h.db.name, "npa_app"))
    for name in ("S3_ENDPOINT", "S3_PUBLIC_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY", "S3_SECRET_KEY"):
        monkeypatch.setenv(name, "http://store.test")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")
    monkeypatch.setenv("AI_EXPLANATIONS", "1")
    monkeypatch.setattr(worker, "create_store", lambda: h.store)
    sent: list[httpx.Request] = []
    explained = threading.Event()

    class Reader:
        def check(self) -> bool:
            return True

        def read(self, path: Path) -> list[OcrPage]:
            assert explained.wait(20)
            os.kill(os.getpid(), signal.SIGTERM)
            return scanned("invented-text one", "two")

    monkeypatch.setattr(worker, "mineru_provider", Reader)

    def answer(request: httpx.Request) -> httpx.Response:
        request.read()
        sent.append(request)
        match request.url.host:
            case "api.groq.com":
                return httpx.Response(500)
            case "generativelanguage.googleapis.com":
                reply: Json = PARSED.model_dump()
                if b"sections" not in request.content:
                    reply = {"items": [{"number": 1, "correct": "why", "options": []}]}
                    explained.set()
                parts = [{"text": json.dumps(reply)}]
                return httpx.Response(200, json={"candidates": [{"content": {"parts": parts}}]})
        raise AssertionError(request.url)

    monkeypatch.setattr(httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(answer)))
    levels = {name: logging.getLogger(name).level for name in ("httpx", "httpcore")}
    too_long = threading.Timer(45, os.kill, (os.getpid(), signal.SIGTERM))
    too_long.start()
    yield sent
    too_long.cancel()
    for name, level in levels.items():
        logging.getLogger(name).setLevel(level)


def test_what_the_first_reply_lacks_goes_to_gemini(
    network: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    def loop(pool: Any, llm: Any, stop: threading.Event, now: Any, again: Any) -> None:
        again("prompt", {})
        stop.set()

    monkeypatch.setattr(worker, "explain_loop", loop)
    worker.main()
    assert [r.url.path for r in network] == ["/v1beta/models/gemini-test:generateContent"]


def test_the_worker_does_both_jobs_and_stops_after_the_ones_in_progress(
    h: Harness,
    cookie: str,
    network: list[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    question = [{"number": 1, "questionType": "short_answer", "prompt": "Name it", "options": []}]
    _, tid, _ = typed_test(h, "wk-main@test.local", question, [{"number": 1, "answers": ["x"]}])
    call(h, "select app.explain_enqueue(%s)", tid)
    first, second = seed(h, cookie, "scan"), seed(h, cookie, "scan")
    pools: list[Any] = []
    real = worker.open_pool

    def open_pool(url: str, max_size: int = 0) -> Any:
        pools.append(real(url, max_size=max_size))
        return pools[-1]

    monkeypatch.setattr(worker, "open_pool", open_pool)
    with caplog.at_level(logging.INFO):
        worker.main()

    assert (first.job["state"], first.questions) == ("done", [1, 2])
    assert (second.job["state"], second.job["attempts"]) == ("queued", 0)
    explained = h.owner_rows("select state, attempts from explain_jobs where test_id = %s", (tid,))
    assert explained == [{"state": "done", "attempts": 1}]
    assert [(p.max_size, p.closed) for p in pools] == [(4, True)]
    model = "https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent"
    headers = {str(r.url): r.headers for r in network}
    assert headers[model]["x-goog-api-key"] == "gemini-key"
    assert len(network) == 3  # the questions; Groq, then Gemini, for the explanation
    logged = [(r.name, r.getMessage()) for r in caplog.records]
    assert logged == [
        ("npa.explain", "AI explanations are on (AI_EXPLANATIONS)"),
        ("npa.explain", "llm provider groq failed: provider_error"),
    ]


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_with_explanations_off_the_worker_reads_files_and_leaves_old_jobs_alone(
    h: Harness,
    cookie: str,
    network: list[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    value: str | None,
) -> None:
    monkeypatch.delenv("AI_EXPLANATIONS")
    if value is not None:
        monkeypatch.setenv("AI_EXPLANATIONS", value)
    h.owner_rows("delete from ocr_jobs where state = 'queued'")
    h.owner_rows("delete from explain_jobs")
    question = [{"number": 1, "questionType": "short_answer", "prompt": "Name it", "options": []}]
    _, tid, _ = typed_test(h, f"wk-off-{value}@test.local", question, [{"number": 1, "answers": ["x"]}])
    call(h, "select app.explain_enqueue(%s)", tid)
    s = seed(h, cookie, "scan")

    class Reader:
        def check(self) -> bool:
            return True

        def read(self, path: Path) -> list[OcrPage]:
            time.sleep(1)  # long enough for a loop that should not run to take the job
            os.kill(os.getpid(), signal.SIGTERM)
            return scanned("invented-text one", "two")

    monkeypatch.setattr(worker, "mineru_provider", Reader)
    with caplog.at_level(logging.INFO, logger="npa"):
        worker.main()
    assert (s.job["state"], s.questions) == ("done", [1, 2])
    waiting = h.owner_rows("select state, attempts from explain_jobs where test_id = %s", (tid,))
    assert waiting == [{"state": "queued", "attempts": 0}]
    assert len(network) == 1 and b"sections" in network[0].content  # only the questions of the file
    assert [r.getMessage() for r in caplog.records] == ["AI explanations are off (AI_EXPLANATIONS)"]
    h.owner_rows("delete from explain_jobs")  # the next worker of this file must not find it


def test_a_stop_while_the_ai_writes_waits_until_the_explanations_are_saved(
    h: Harness, network: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    question = [{"number": 1, "questionType": "short_answer", "prompt": "Name it", "options": []}]
    _, tid, _ = typed_test(h, "wk-stop@test.local", question, [{"number": 1, "answers": ["x"]}])
    h.owner_rows("delete from ocr_jobs where state = 'queued'")
    call(h, "select app.explain_enqueue(%s)", tid)
    main_ended = threading.Event()

    def slow_answer(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.groq.com"
        os.kill(os.getpid(), signal.SIGTERM)
        assert not main_ended.wait(1)  # paid for, so it must still be saved
        content = json.dumps({"items": [{"number": 1, "correct": "why", "options": []}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(slow_answer)))
    worker.main()
    main_ended.set()
    jobs = h.owner_rows("select state, attempts from explain_jobs where test_id = %s", (tid,))
    assert jobs == [{"state": "done", "attempts": 1}]
    saved = h.owner_rows("select correct from keys.question_explanations where test_id = %s", (tid,))
    assert saved == [{"correct": "why"}]


def test_incomplete_storage_settings_stop_the_worker(
    network: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker, "create_store", lambda: None)
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == "Storage settings are incomplete"
    assert network == []


# ---- reading on this machine ----


FAKE = Path(__file__).parent / "fake_ocr.py"


def mineru(tmp_path: Path, what: str = "result", *texts: str) -> MineruOcrProvider:
    pages = [
        {"page_idx": n, "blocks": [{"type": "text", "content": [{"type": "text", "content": text}]}]}
        for n, text in enumerate(texts or ("invented-text one", "two"))
    ]
    (tmp_path / "found.json").write_text(json.dumps({"pages": pages}))
    command = [sys.executable, str(FAKE), what, str(tmp_path / "found.json")]
    return MineruOcrProvider(command, tmp_path / "home", limit=20)


def readings(tmp_path: Path) -> int:
    runs = tmp_path / "runs"
    return len(runs.read_text().split()) if runs.exists() else 0


def read_once(h: Harness, provider: MineruOcrProvider, out: Outside, parser: bool = True) -> bool:
    return worker.run_once(out, out, provider, out.clock, parser=out.parse if parser else None)


def test_the_folder_of_the_reader_is_beside_the_backend() -> None:
    assert (worker.OCR_FOLDER / "read.py").is_file()
    assert (worker.OCR_FOLDER / "models.sha256").is_file()


def test_a_worker_without_mineru_reads_a_text_layer_and_leaves_the_rest(
    h: Harness,
    cookie: str,
    network: list[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("AI_EXPLANATIONS")
    scan, key, typed = (seed(h, cookie, kind) for kind in ("scan", "key", "text layer"))
    monkeypatch.setattr(worker, "mineru_provider", lambda: mineru(tmp_path, "broken"))
    real = worker.run_once

    def until_idle(*args: Any) -> bool:
        worked = real(*args)
        if not worked:
            os.kill(os.getpid(), signal.SIGTERM)
        return worked

    monkeypatch.setattr(worker, "run_once", until_idle)
    with caplog.at_level(logging.INFO, logger="npa"):
        worker.main()
    assert (typed.job["state"], typed.job["attempts"], typed.questions) == ("done", 1, [1, 2])
    for s in (scan, key):
        assert (s.job["state"], s.job["attempts"], s.job["lease_until"]) == ("queued", 0, None)
    assert len(network) == 1
    assert "Read scans on this machine" in caplog.records[0].getMessage()


def test_a_scan_that_waited_is_read_by_the_worker_that_has_mineru(h: Harness, cookie: str) -> None:
    """Older than the file with text, so it must not stand in its way either."""
    scan, typed, light, full = seed(h, cookie, "scan"), seed(h, cookie, "text layer"), Outside(h), Outside(h)
    assert [light.once(mineru=False), light.once(mineru=False)] == [True, False]
    assert (typed.job["state"], scan.job["state"], light.readings) == ("done", "queued", 0)
    assert full.once() and (scan.job["state"], scan.job["attempts"]) == ("done", 1)


def test_an_interrupted_scan_and_a_file_of_unknown_kind_wait_for_mineru_too(h: Harness, cookie: str) -> None:
    s, unknown, light = seed(h, cookie, "scan"), seed(h, cookie, "scan"), Outside(h)
    h.owner_rows("update test_assets set has_text_layer = null where id = %s", (unknown.asset_id,))
    h.owner_rows(
        "update ocr_jobs set state = 'running', attempts = 1, lease_until = %s where asset_id = %s",
        (h.now - timedelta(minutes=1), s.asset_id),
    )
    assert not light.once(mineru=False)
    assert (s.job["state"], s.job["attempts"], unknown.job["attempts"]) == ("running", 1, 0)


def test_a_worker_with_and_one_without_mineru_never_read_the_same_file(h: Harness, cookie: str) -> None:
    s = seed(h, cookie, "text layer")
    workers = [Outside(h), Outside(h)]
    ready = threading.Barrier(2)
    took: list[bool] = []

    def work(out: Outside, mineru: bool) -> None:
        out.during["app.ocr_claim"] = lambda: ready.wait(10)
        took.append(out.once(mineru=mineru))

    threads = [threading.Thread(target=work, args=pair) for pair in zip(workers, (True, False), strict=True)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(took) == [False, True] and sum(len(out.parsed) for out in workers) == 1
    assert (s.job["state"], s.job["attempts"], s.questions) == ("done", 1, [1, 2])


@pytest.mark.parametrize("left_in_env", [{}, {"OCR_ENGINE": "paddle", "BAIDU_OCR_ACCESS_TOKEN": "x"}])
def test_mineru_reads_the_file_and_the_worker_stops_after_it(
    h: Harness,
    cookie: str,
    network: list[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    left_in_env: dict[str, str],
) -> None:
    """A stop while the file is read lets this job finish and starts no other. Settings of the reader that was
    removed (#243) change nothing."""
    h.owner_rows("delete from explain_jobs")
    first, second = seed(h, cookie, "scan"), seed(h, cookie, "scan")
    for name in ("OCR_ENGINE", "BAIDU_OCR_ACCESS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in left_in_env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(worker, "mineru_provider", lambda: mineru(tmp_path, "stop the worker"))
    with caplog.at_level(logging.DEBUG, logger="npa"):
        worker.main()
    assert (first.job["state"], first.questions) == ("done", [1, 2])
    assert first.texts == [(1, "invented-text one"), (2, "two")]
    assert (second.job["state"], second.job["attempts"]) == ("queued", 0)
    assert {r.url.host for r in network} == {"generativelanguage.googleapis.com"}
    assert [r.getMessage() for r in caplog.records] == ["AI explanations are on (AI_EXPLANATIONS)"]


def test_answers_from_a_scanned_key_are_all_flagged(h: Harness, cookie: str, tmp_path: Path) -> None:
    s, out = seed(h, cookie, "key"), Outside(h)
    assert read_once(h, mineru(tmp_path, "result", "1. TRUE 2. FALSE"), out)
    assert s.answers == {1: ["TRUE"], 2: ["FALSE"]}
    assert all(item["flagged"] for item in items(h, s.test_id).values())


@pytest.mark.parametrize("state", ["queued", "running"])
def test_a_job_that_waits_at_the_old_service_is_read_here(
    h: Harness, cookie: str, tmp_path: Path, state: str
) -> None:
    """PaddleOCR, until #243. Its worker may have stopped while it waited."""
    s, out = seed(h, cookie, "scan"), Outside(h)
    h.owner_rows(
        """update ocr_jobs set provider_job_id = 'job-1', state = %s, attempts = 1, lease_until = %s
           where asset_id = %s""",
        (state, h.now - timedelta(seconds=1), s.asset_id),
    )
    assert read_once(h, mineru(tmp_path), out)
    assert (s.job["state"], s.questions, readings(tmp_path)) == ("done", [1, 2], 1)


@pytest.mark.parametrize("step", ["lock ocr_jobs", "insert page_texts"])
def test_a_database_error_after_reading_does_not_read_again(
    h: Harness, cookie: str, tmp_path: Path, step: str
) -> None:
    s, out, provider = seed(h, cookie, "scan"), Outside(h), mineru(tmp_path)

    def fail() -> None:
        raise RuntimeError("no database")

    out.during[step] = fail
    assert read_once(h, provider, out)
    assert (s.job["state"], s.job["error_code"], s.texts) == ("queued", "provider_error", [])
    out.clock.at += timedelta(seconds=60)
    assert read_once(h, provider, out)
    assert (s.job["state"], s.questions, readings(tmp_path)) == ("done", [1, 2], 1)


@pytest.mark.parametrize(
    "refused",
    [[(0, "one")], [(0, "one"), (0, "two")], [(1, "one"), (2, "two")], [(0, "one"), (1, "\ud800")]],
    ids=["a page missing", "a page twice", "a page out of range", "text that cannot be stored"],
)
def test_a_refused_reading_is_done_again(
    h: Harness, cookie: str, tmp_path: Path, refused: list[tuple[int, str]]
) -> None:
    s, out, provider = seed(h, cookie, "scan"), Outside(h), mineru(tmp_path)
    found = tmp_path / "found.json"
    good = found.read_text()
    pages = [{"page_idx": n, "blocks": [{"type": "text", "content": text}]} for n, text in refused]
    found.write_text(json.dumps({"pages": pages}))
    assert read_once(h, provider, out)
    assert (s.job["state"], s.job["error_code"], s.texts) == ("queued", "bad_result", [])
    found.write_text(good)
    out.clock.at += timedelta(seconds=60)
    assert read_once(h, provider, out)
    assert (s.job["state"], s.questions, readings(tmp_path)) == ("done", [1, 2], 2)


def test_a_reader_that_crashes_fails_one_job_and_is_logged_by_code(
    h: Harness, cookie: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    with caplog.at_level(logging.DEBUG, logger="npa"):
        assert read_once(h, mineru(tmp_path, "broken"), out)
    assert (s.job["state"], s.job["error_code"], s.texts) == ("queued", "provider_error", [])
    assert [r.getMessage() for r in caplog.records] == [f"OCR job {s.job['id']}: provider_error"]
    assert read_once(h, mineru(tmp_path), out) is False  # waits a minute, and the worker goes on
    out.clock.at += timedelta(seconds=60)
    assert read_once(h, mineru(tmp_path), out)
    assert s.job["state"] == "done"


@pytest.mark.parametrize("texts", [("one",), ("one", "two", "three")])
def test_a_reading_with_another_number_of_pages_stores_nothing(
    h: Harness, cookie: str, tmp_path: Path, texts: tuple[str, ...]
) -> None:
    s, out = seed(h, cookie, "scan"), Outside(h)
    assert read_once(h, mineru(tmp_path, "result", *texts), out)
    assert (s.job["error_code"], s.texts) == ("bad_result", [])


def test_a_scan_with_too_many_pages_fails_for_good_and_says_why(
    h: Harness, cookie: str, tmp_path: Path
) -> None:
    pages = MAX_SCAN_PAGES + 1
    s, out = seed(h, cookie, "scan", pages=pages, data=make_pdf(pages, None)), Outside(h)
    assert read_once(h, mineru(tmp_path), out)
    assert s.settled == ("failed", 1, "scan_too_long", None, True)
    assert (readings(tmp_path), s.texts) == (0, [])
    shown = h.call(cookie, "GET", f"/api/tests/{s.test_id}").json
    assert shown["ocr"] == {"state": "failed", "errorCode": "scan_too_long"}


# ---- the database role of the worker for a server ----


def test_the_role_of_the_worker_reads_files_and_can_sign_nobody_in(h: Harness, cookie: str) -> None:
    """deploy/worker-role.sql, which add-tunnel-user.sh runs on the server. It lists the functions of the
    worker, so it changes when a migration changes one of them."""
    with h.db.owner_pool.connection() as conn:
        conn.execute((Path(__file__).parents[2] / "deploy/worker-role.sql").read_bytes())
    pool = open_pool(url_for(h.db.name, "npa_worker"), max_size=2)
    try:
        for kind in KINDS:
            s, out = seed(h, cookie, kind), outside(h, kind)
            out.pool = pool
            assert out.once(s.parser) and s.job["state"] == "done"
        s, out = seed(h, cookie, "scan"), Outside(h)
        out.pool, out.fails["ocr"] = pool, OcrError("bad_result")
        assert out.once() and s.settled[:3] == ("queued", 1, "bad_result")
        question = [{"number": 1, "questionType": "short_answer", "prompt": "Name it", "options": []}]
        _, tid, _ = typed_test(h, "wk-role@test.local", question, [{"number": 1, "answers": ["x"]}])
        call(h, "select app.explain_enqueue(%s)", tid)
        reply = {"explanations": [{"number": 1, "correct": "Because x.", "options": [], "quotes": []}]}
        for _ in range(2):  # whatever the reply is worth, the job is claimed and given back or done
            worker.explain_once(pool, lambda _prompt, _schema: reply, Clock(h.now))
        [job] = h.owner_rows("select * from explain_jobs where test_id = %s", (tid,))
        assert job["attempts"] == 1 and job["state"] != "running"
        with h.db.owner_pool.connection() as conn:
            functions = conn.execute(
                """select 'app.' || proname as name from pg_proc
                   where pronamespace = 'app'::regnamespace
                     and has_function_privilege('npa_worker', oid, 'execute')
                     and not has_function_privilege('npa_teacher', oid, 'execute')"""
            ).fetchall()
        needed = {"app.ocr_claim", "app.ocr_finish", "app.explain_claim", "app.explain_finish"}
        assert {row["name"] for row in functions} == needed
        # Its own rights only: what a teacher may do comes with `set role`, which the policies look at.
        with pool.connection() as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("select 1 from tests")
        for call_ in ("login_lookup('a@test.local')", "session_create(gen_random_uuid(), 'x', now())"):
            with pool.connection() as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(f"select app.{call_}".encode())
        for role in ("npa_admin", "npa_student", "npa_app"):
            with pool.connection() as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(f"set role {role}".encode())
    finally:
        pool.close()
        with h.db.owner_pool.connection() as conn:
            conn.execute("drop owned by npa_worker")
            conn.execute("drop role npa_worker")


def test_the_role_of_the_reader_on_the_server_reads_files_and_nothing_more(h: Harness, cookie: str) -> None:
    """Made by a migration. `npa-migrate` gives it a password, and it cannot sign in without one."""
    pool = open_pool(url_for(h.db.name, "npa_reader"), max_size=2)
    try:
        s, out = seed(h, cookie, "text layer"), Outside(h)
        out.pool = pool
        assert out.once(mineru=False) and s.job["state"] == "done"
        s, out = seed(h, cookie, "text layer"), Outside(h)
        out.pool, out.fails["parse"] = pool, OcrError("parse_failed")
        assert out.once(mineru=False) and s.settled[:3] == ("queued", 1, "parse_failed")
        functions = h.owner_rows(
            """select oid::regprocedure::text as name from pg_proc
               where pronamespace = 'app'::regnamespace
                 and has_function_privilege('npa_reader', oid, 'execute')
                 and not has_function_privilege('npa_teacher', oid, 'execute')"""
        )
        assert sorted(row["name"].split("(")[0] for row in functions) == ["app.ocr_claim", "app.ocr_finish"]
        for refused in ("select 1 from tests", "set role npa_app", "set role npa_admin"):
            with pool.connection() as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(refused.encode())
    finally:
        pool.close()


def test_migrate_gives_the_reader_its_password_only_when_there_is_one(
    h: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    [migrate] = entry_points(group="console_scripts", name="npa-migrate")

    def has_password() -> bool:
        [row] = h.owner_rows("select rolpassword is not null yes from pg_authid where rolname = 'npa_reader'")
        return bool(row["yes"])

    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.delenv("APP_DB_PASSWORD", raising=False)
    monkeypatch.setenv("READER_DB_PASSWORD", "")
    try:
        migrate.load()()
        assert not has_password()
        monkeypatch.setenv("READER_DB_PASSWORD", "zorb-password")
        migrate.load()()
        assert has_password() and "zorb" not in capsys.readouterr().out
    finally:
        h.owner_rows("alter role npa_reader password null")
