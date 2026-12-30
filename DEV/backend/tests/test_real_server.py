"""The `npa-api` process over real sockets: what its log says after a 500 (#130), and what someone who is
not signed in can make it hold (#282). uvicorn writes to the log and buffers bodies on its own, so the test
client is not enough."""

import json
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from m3_helpers import make_class_with_students, publish_test

from conftest import PASSWORD, Harness
from npa_api.testing import url_for

MB = 1024 * 1024
ANSWER, TEXT, EMAIL = "zorbanswer", "zorbpassage", "zorb-secret@test.local"
KEY = "zorbkey"
FORGED = "npa_session=" + "A" * 43


@dataclass
class Server:
    port: int
    process: subprocess.Popen[bytes]
    log_file: Path
    temp: Path

    def log(self) -> str:
        return self.log_file.read_text(encoding="utf-8")

    def memory(self) -> int:
        out = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(self.process.pid)], capture_output=True, check=True
        )
        return int(out.stdout) * 1024

    def open(self, method: str, path: str, cookie: str | None, length: int, *extra: str) -> socket.socket:
        lines = [f"{method} {path} HTTP/1.1", "host: x", *extra]
        lines += (
            [] if any(e.startswith("content-type") for e in extra) else ["content-type: application/json"]
        )
        lines += [f"cookie: {cookie}"] if cookie else []
        lines += [f"content-length: {length}"] if length >= 0 else ["transfer-encoding: chunked"]
        s = socket.create_connection(("127.0.0.1", self.port), timeout=20)
        s.sendall("\r\n".join([*lines, "", ""]).encode())
        return s

    def call(self, method: str, path: str, cookie: str | None, body: bytes, *extra: str) -> tuple[int, Any]:
        with self.open(method, path, cookie, len(body), *extra) as s:
            s.sendall(body)
            return answer(s)


def answer(s: socket.socket) -> tuple[int, Any]:
    """The whole reply, by its Content-Length: the server may leave the connection open."""
    data = b""
    while (split := data.partition(b"\r\n\r\n"))[1] == b"" or len(split[2]) < length_of(split[0]):
        piece = s.recv(65536)
        if not piece:
            raise ConnectionError("closed before a whole answer")
        data += piece
    head, _, body = data.partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(body) if body else None


def length_of(head: bytes) -> int:
    found = re.search(rb"(?i)content-length: (\d+)", head)
    return int(found[1]) if found else 0


def start(tmp_path: Path, **env: str) -> Server:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
    temp = tmp_path / "temp"
    temp.mkdir()
    log_file = tmp_path / "server.log"
    with log_file.open("wb") as out:
        process = subprocess.Popen(
            [sys.executable, "-c", "from npa_api.server import main; main()"],
            env={"PATH": os.environ["PATH"], "PORT": str(port), "TMPDIR": str(temp), **env},
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    return Server(port, process, log_file, temp)


@pytest.fixture(scope="module")
def server(h: Harness, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Server]:
    made = start(tmp_path_factory.mktemp("server"), DATABASE_URL=url_for(h.db.name, "npa_app"))
    deadline = time.monotonic() + 30
    while "Uvicorn running" not in made.log():
        assert made.process.poll() is None and time.monotonic() < deadline, made.log()
        time.sleep(0.1)
    yield made
    made.process.terminate()
    made.process.wait(15)


def sign_in(h: Harness, server: Server, role: str) -> str:
    h.create_user(email := f"real-{role}@test.local", role)
    return cookie_of(server, email)


def cookie_of(server: Server, email: str) -> str:
    """The harness clock stands still in the past, so the session is made by the real server."""
    body = json.dumps({"email": email, "password": PASSWORD}).encode()
    with server.open("POST", "/api/auth/login", None, len(body)) as s:
        s.sendall(body)
        head = s.recv(65536).decode()
    found = re.search(r"(?i)set-cookie: (npa_session=[^;]+)", head)
    assert found, head
    return found[1]


@pytest.fixture(scope="module")
def teacher(h: Harness, server: Server) -> str:
    return sign_in(h, server, "teacher")


@pytest.fixture(scope="module")
def test_url(server: Server, teacher: str) -> str:
    body = {
        "title": "Zorbs",
        "sourceType": "self_authored",
        "testType": "course",
        "durationMinutes": 60,
        "authoring": "manual",
    }
    status, made = server.call("POST", "/api/tests", teacher, json.dumps(body).encode())
    assert status == 201, made
    return f"/api/tests/{made['id']}"


# ---- #130: the log of a 500 ----


@contextmanager
def refused_rows(h: Harness, table: str) -> Iterator[None]:
    """PostgreSQL refuses every new row of the table, and its error prints the row."""
    h.owner_rows(f"alter table {table} add constraint zorb_refused check (false) not valid")
    try:
        yield
    finally:
        h.owner_rows(f"alter table {table} drop constraint zorb_refused")


def test_a_500_logs_where_it_happened_and_nothing_that_was_sent(
    h: Harness, server: Server, teacher: str, test_url: str
) -> None:
    admin = sign_in(h, server, "admin")
    status, made = server.call("POST", "/api/classes", teacher, b'{"name": "Zorb class"}')
    assert status == 201, made
    question = {"number": 1, "questionType": "short_answer", "prompt": TEXT, "answers": [ANSWER]}
    sections = {"sections": [{"title": "One", "body": TEXT, "questions": [question]}]}
    for table, method, path, cookie, body in (
        ("sections", "PUT", f"{test_url}/structure", teacher, sections),
        ("keys.answer_key_items", "PUT", f"{test_url}/structure", teacher, sections),
        ("users", "POST", "/api/admin/teachers", admin, {"email": EMAIL, "displayName": TEXT}),
        ("invites", "POST", f"/api/classes/{made['id']}/invites", teacher, {"expiresInDays": 7}),
    ):
        before = len(server.log())
        with refused_rows(h, table):
            answered = server.call(method, path, cookie, json.dumps(body).encode())
        assert answered == (500, {"error": "internal_error"}), table
        log = server.log()[before:]
        for private in (ANSWER, TEXT, EMAIL, "Failing row", "violates"):
            assert private not in log, table
        # One full record: the type, the code and the constraint, then every frame.
        assert "Unhandled error\npsycopg.errors.CheckViolation 23514 zorb_refused\n  /" in log
        assert log.count("Unhandled error") == 1
        assert re.search(r"npa_api/\w+/infrastructure/\w+\.py:\d+ in \w+", log), log
        assert log.count("in run_in_threadpool") == 1, "uvicorn wrote the frames again"


def test_a_500_while_a_student_saves_or_submits_logs_no_answer(h: Harness, server: Server) -> None:
    h.create_user(email := "real-room@test.local", "teacher")
    owner = h.login(email)
    exam = publish_test(h, owner, answers={1: [KEY]})
    class_id, [student] = make_class_with_students(h, owner, 1)
    body = {"testId": exam, "classId": class_id, "opensAt": "2026-01-01T00:00:00Z",
            "dueAt": "2099-01-01T00:00:00Z", "maxAttempts": 1, "mode": "exam"}  # fmt: skip
    assignment = h.call(owner, "POST", "/api/assignments", body)
    assert assignment.status == 201, assignment.json
    cookie = cookie_of(server, student.email)

    def send(method: str, path: str, body: Any) -> tuple[int, Any]:
        return server.call(method, path, cookie, json.dumps(body).encode())

    status, made = send(
        "POST", f"/api/my/assignments/{assignment.json['id']}/attempts", {"device": "desktop"}
    )
    assert status == 200, made
    url = f"/api/attempts/{made['attemptId']}"
    writer = {"writerToken": send("POST", f"{url}/claim", {})[1]["writerToken"]}
    saved = {**writer, "items": [{"number": 1, "value": ANSWER, "markedForReview": False, "seq": 1}]}
    for table, method, action, sent in (
        ("attempt_answers", "PUT", "answers", saved),
        ("attempts", "POST", "submit", writer),
        ("keys.grading_items", "POST", "submit", writer),
    ):
        before = len(server.log())
        with refused_rows(h, table):
            answered = send(method, f"{url}/{action}", sent)
        assert answered == (500, {"error": "internal_error"}), table
        log = server.log()[before:]
        for private in (ANSWER, KEY, writer["writerToken"], student.email, "Failing row", "violates"):
            assert private not in log, table
        assert "Unhandled error\npsycopg.errors.CheckViolation 23514 zorb_refused\n  /" in log
        if action == "answers":  # stored now, so the refused submits have an answer to show
            assert send(method, f"{url}/{action}", sent)[0] == 200


def test_a_startup_error_still_says_why(tmp_path: Path) -> None:
    failed = start(tmp_path)
    assert failed.process.wait(30) != 0
    assert "DATABASE_URL is required" in failed.log()


# ---- #282: bodies ----


@pytest.mark.parametrize("cookie", [None, FORGED])
@pytest.mark.parametrize("path", ["structure", "import", "pdf"])
def test_a_caller_without_a_session_cannot_fill_memory_or_disk(
    server: Server, test_url: str, cookie: str | None, path: str
) -> None:
    """40 callers each send all but the last byte of 3 MB, half of them without saying how much will come."""
    method = "POST" if path == "import" else "PUT"
    callers, size = 40, 3 * MB
    before = server.memory()
    held = [
        server.open(
            method, f"{test_url}/{path}", cookie, size if n % 2 else -1, "content-type: application/pdf"
        )
        for n in range(callers)
    ]
    try:
        for n, s in enumerate(held):
            s.sendall(b"x" * (size - 1) if n % 2 else b"%x\r\n" % size + b"x" * (size - 1))
        grown = server.memory() - before
        # Holding them would take 120 MB. 64 KB each is 2.5 MB; the rest is the server's own.
        assert grown < 40 * MB, f"{grown / MB:.0f} MB"
        assert list(server.temp.iterdir()) == []
        for s in held[::2]:  # endless as far as the server knows, so answered at once
            assert answer(s) == (401, {"error": "unauthenticated"})
        for s in held[1::2]:
            s.sendall(b"x")
            assert answer(s) == (401, {"error": "unauthenticated"})
    finally:
        for s in held:
            s.close()


@pytest.mark.parametrize(
    ("cookie", "size", "expected"),
    [
        ("teacher", 6_400_000, (413, {"error": "too_large"})),
        (None, 4 * MB, (401, {"error": "unauthenticated"})),
        (FORGED, 4 * MB, (401, {"error": "unauthenticated"})),
    ],
)
def test_a_refusal_arrives_even_when_the_connection_closes_after_it(
    server: Server, teacher: str, test_url: str, cookie: str | None, size: int, expected: tuple[int, Any]
) -> None:
    """As through the Vite dev proxy, which asks to close. Closing on unread bytes resets the connection."""
    cookie = teacher if cookie == "teacher" else cookie
    for _ in range(20):
        got = server.call("PUT", f"{test_url}/structure", cookie, b"x" * size, "connection: close")
        assert got == expected


def test_more_than_the_server_reads_on_is_refused_at_once(
    server: Server, teacher: str, test_url: str
) -> None:
    with server.open("PUT", f"{test_url}/structure", teacher, 31 * MB) as s:  # and nothing is sent
        started = time.monotonic()
        assert answer(s) == (413, {"error": "too_large"})
        assert time.monotonic() - started < 5
