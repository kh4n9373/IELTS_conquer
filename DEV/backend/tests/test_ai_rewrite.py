"""`npa-ai-rewrite`: has the AI write chosen stored explanations again. Invented content only."""

import re
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from test_ai_gate import make
from test_explain_db import assign, call, new_key, typed_test
from test_explain_review import explain, review, states, submit
from test_explain_worker import Clock, During, FakeLlm, asked, job_states
from test_manual_tests import create

from conftest import Harness
from npa_api import cli
from npa_api.shared.infrastructure.db import Conn
from npa_api.worker import explain_once

QUESTIONS = [
    {"number": n, "questionType": "multiple_choice", "prompt": f"PROMPT-{n}", "options": ["x", "y"]}
    for n in range(1, 4)
]
KEY = [{"number": n, "answers": ["A"]} for n in range(1, 4)]


@pytest.fixture(autouse=True)
def clean(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setenv("AI_EXPLANATIONS", "1")
    h.owner_rows("delete from explain_jobs")


def explained(h: Harness, email: str) -> str:
    """Three questions with the texts OLD-1 to OLD-3, and no job."""
    _, tid, _ = typed_test(h, email, QUESTIONS, KEY, body="PASSAGE-TEXT")
    h.owner_rows("update tests set title = 'Đề ong' where id = %s", (tid,))
    explain_all(h, tid)
    return tid


def queue(h: Harness, tid: str) -> None:
    call(h, "select app.explain_enqueue(%s)", tid)


def explain_all(h: Harness, tid: str) -> None:
    """As the worker leaves them: each written for the question as it is now."""
    queue(h, tid)
    assert work(h, "OLD")
    h.owner_rows("delete from explain_jobs where test_id = %s", (tid,))


class Named(During):
    """Writes `<name>-<number>`, after `act` ran while the job was waiting for it."""

    def __init__(self, name: str, act: Any = lambda: None, **more: Any) -> None:
        super().__init__(act, **more)
        self.name = name

    def __call__(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        reply = super().__call__(prompt, schema)
        for entry in reply["items"]:
            entry["correct"] = f"{self.name}-{entry['number']}"
        return reply


def work(h: Harness, name: str, act: Any = lambda: None, **more: Any) -> list[list[int]]:
    """Runs one job. Returns the question numbers of each request."""
    llm = Named(name, act, **more)
    assert explain_once(h.db.app_pool, llm, Clock(h.now))
    return asked(llm)


def rewrite(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr("sys.argv", ["npa-ai-rewrite", *args])
    cli.ai_rewrite_command()


def texts(h: Harness, tid: str) -> dict[int, str]:
    found = h.owner_rows(
        "select q.number, e.correct from keys.question_explanations e"
        " join questions q on q.id = e.question_id where e.test_id = %s order by q.number",
        (tid,),
    )
    return {r["number"]: r["correct"] for r in found}


OLD = {1: "OLD-1", 2: "OLD-2", 3: "OLD-3"}


def test_only_the_chosen_questions_are_written_again(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    tid = explained(h, "rw-1@test.local")
    rewrite(monkeypatch, tid, "3", "1", "3", "--yes")
    assert (texts(h, tid), job_states(h, tid)) == ({2: "OLD-2"}, ["queued"])
    assert work(h, "NEW") == [[1, 3]]
    assert texts(h, tid) == {1: "NEW-1", 2: "OLD-2", 3: "NEW-3"}
    assert job_states(h, tid) == ["done"]


def test_without_the_flag_it_only_says_what_it_would_do(
    h: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tid = explained(h, "rw-2@test.local")
    rewrite(monkeypatch, tid, "1", "3")
    out = capsys.readouterr().out
    assert (texts(h, tid), job_states(h, tid)) == (OLD, [])
    assert "Đề ong" in out and "1, 3" in out and "--yes" in out
    # One group, at most three requests a try (Groq, Gemini in its place, Gemini for the rest), three tries.
    assert "tối đa 9 lần" in out
    assert not re.search("PROMPT|PASSAGE|OLD-", out)


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_while_explanations_are_off_it_refuses_and_deletes_nothing(
    h: Harness, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    tid = explained(h, f"rw-off-{value}@test.local")
    monkeypatch.delenv("AI_EXPLANATIONS")
    if value is not None:
        monkeypatch.setenv("AI_EXPLANATIONS", value)
    with pytest.raises(SystemExit) as stop:
        rewrite(monkeypatch, tid, "1", "--yes")
    assert "AI_EXPLANATIONS=1" in str(stop.value.code)
    assert (texts(h, tid), job_states(h, tid)) == (OLD, [])


def test_the_summary_counts_the_questions_the_worker_writes_anyway(
    h: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tid = explained(h, "rw-3@test.local")
    new_key(h, tid, {2: ["B"]})
    rewrite(monkeypatch, tid, "1", "--yes")
    assert "1 câu khác" in capsys.readouterr().out
    assert work(h, "NEW") == [[1, 2]]


def test_one_wrong_number_changes_nothing(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    more = [{**QUESTIONS[0], "number": n, "prompt": f"PROMPT-{n}"} for n in (4, 5)]
    key = [*KEY, *({"number": n, "answers": ["A"]} for n in (4, 5))]
    _, tid, _ = typed_test(h, "rw-4@test.local", [*QUESTIONS, *more], key)
    explain(h, tid, 1, "OLD-1", {})
    explain(h, tid, 2, "MINE", {}, source="teacher")
    explain(h, tid, 4, "OLD-4", {})
    new_key(h, tid, {4: []})  # the AI writes nothing without an answer
    before = texts(h, tid)
    with pytest.raises(SystemExit) as stop:
        rewrite(monkeypatch, tid, "1", "2", "3", "4", "99", "--yes")
    lines = str(stop.value.code).splitlines()
    assert [line for line in lines if "câu 1:" in line.lower()] == []
    for number, reason in [
        (2, "giáo viên"),
        (3, "chưa có Lời giải thích"),
        (4, "chưa có đáp án"),
        (99, "không có trong Đề"),
    ]:
        assert [reason in line for line in lines if f"Câu {number}:" in line] == [True]
    assert not re.search("PROMPT|MINE|OLD-", "\n".join(lines))
    assert (texts(h, tid), job_states(h, tid)) == (before, [])


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "Cách dùng"),
        (["{tid}"], "Cách dùng"),
        (["{tid}", "--yes"], "Cách dùng"),
        (["not-a-code", "1", "--yes"], "Mã Đề không đúng"),
        (["{tid}", "1", "two", "--yes"], "Số câu"),
        (["{tid}", "1", "--yess"], "Số câu"),
        ([str(uuid4()), "1", "--yes"], "Không có Đề nào"),
        (["{draft}", "1", "--yes"], "chưa xuất bản"),
    ],
)
def test_a_wrong_command_gives_a_message(
    h: Harness, monkeypatch: pytest.MonkeyPatch, args: list[str], message: str
) -> None:
    email = f"rw-5-{uuid4()}@test.local"
    tid = explained(h, email)
    draft = create(h, h.login(email))
    with pytest.raises(SystemExit) as stop:
        rewrite(monkeypatch, *(a.format(tid=tid, draft=draft) for a in args))
    assert message in str(stop.value.code)  # a text as the code also means exit status 1
    assert (texts(h, tid), job_states(h, tid)) == (OLD, [])


def test_a_student_never_reads_the_old_text_again(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    cookie, tid, _ = typed_test(h, "rw-6@test.local", QUESTIONS, KEY)
    asg, [student] = assign(h, cookie, tid)
    assert work(h, "OLD") == [[1, 2, 3]]
    attempt = submit(h, student, asg, {1: "B"})
    assert states(review(h, student, attempt)) == ["ready"] * 3

    rewrite(monkeypatch, tid, "1", "--yes")
    body = review(h, student, attempt)
    assert states(body) == ["pending", "ready", "ready"]
    assert "OLD-1" not in str(body) and "OLD-2" in str(body)

    clock = Clock(h.now)
    for wait in (0, 61, 301):  # the AI does not answer
        clock.at += timedelta(seconds=wait)
        assert explain_once(h.db.app_pool, FakeLlm(fail_all=True), clock)
    assert job_states(h, tid) == ["done", "failed"]
    h.owner_rows("update explain_jobs set created_at = %s", (h.now + timedelta(hours=2, minutes=50),))
    assert states(review(h, student, attempt)) == ["none", "ready", "ready"]


def test_the_gate_asks_for_a_new_grade(h: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "AI_GATE_DIR", tmp_path)
    tid = explained(h, "rw-7@test.local")

    def hashes() -> list[str]:
        return [q["hash"] for q in make(h, monkeypatch, tmp_path, tid)["questions"]]

    graded = hashes()
    rewrite(monkeypatch, tid, "2", "--yes")
    waiting = hashes()
    work(h, "NEW")
    written = hashes()
    assert [a == b for a, b in zip(graded, waiting, strict=True)] == [True, False, True]
    assert [a == b for a, b in zip(graded, written, strict=True)] == [True, False, True]


def test_a_second_run_adds_no_job_and_takes_no_text(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    tid = explained(h, "rw-8@test.local")
    rewrite(monkeypatch, tid, "1", "--yes")
    with pytest.raises(SystemExit, match="Câu 1: chưa có Lời giải thích"):
        rewrite(monkeypatch, tid, "1", "2", "--yes")
    assert texts(h, tid) == {2: "OLD-2", 3: "OLD-3"}
    rewrite(monkeypatch, tid, "2", "--yes")  # another question joins the job that waits
    assert job_states(h, tid) == ["queued"]
    assert work(h, "NEW") == [[1, 2]]


def test_an_answer_asked_for_before_the_command_is_not_stored(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job is writing 1 and 2 for a new key when 1 and 3 are sent back."""
    tid = explained(h, "rw-9@test.local")
    new_key(h, tid, {1: ["B"], 2: ["B"]})
    queue(h, tid)
    assert work(h, "LATE", lambda: rewrite(monkeypatch, tid, "1", "3", "--yes")) == [[1, 2]]
    assert (texts(h, tid), job_states(h, tid)) == ({2: "LATE-2"}, ["done", "queued"])
    assert work(h, "NEW") == [[1, 3]]
    assert texts(h, tid) == {1: "NEW-1", 2: "LATE-2", 3: "NEW-3"}


def test_a_command_during_the_last_failed_try_still_gets_its_job(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = explained(h, "rw-10@test.local")
    new_key(h, tid, {2: ["B"]})
    queue(h, tid)
    h.owner_rows("update explain_jobs set attempts = 2 where test_id = %s", (tid,))
    work(h, "LATE", lambda: rewrite(monkeypatch, tid, "1", "--yes"), fail_all=True)
    assert job_states(h, tid) == ["failed", "queued"]


def test_the_worker_waits_for_a_command_that_is_not_committed(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = explained(h, "rw-11@test.local")
    new_key(h, tid, {1: ["B"]})
    queue(h, tid)
    deleted = threading.Event()
    queue_job = cli.queue_explanations

    def slow_queue(conn: Conn, teacher_id: UUID, test_id: UUID) -> None:
        deleted.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not h.owner_rows(
            "select 1 from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'"
        ):
            time.sleep(0.02)
        queue_job(conn, teacher_id, test_id)

    monkeypatch.setattr(cli, "queue_explanations", slow_queue)
    command = threading.Thread(target=rewrite, args=(monkeypatch, tid, "1", "--yes"))

    def start() -> None:
        command.start()
        assert deleted.wait(5)

    work(h, "LATE", start)
    command.join()
    assert (texts(h, tid), job_states(h, tid)) == ({2: "OLD-2", 3: "OLD-3"}, ["done", "queued"])
