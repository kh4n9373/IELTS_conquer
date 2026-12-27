import re
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from test_explain_db import call, new_key, typed_test

from conftest import Harness
from npa_api.tutoring.application.ports import LlmCut, LlmError
from npa_api.worker import explain_once as run_once

QUESTIONS = [
    {"number": n, "questionType": "multiple_choice", "prompt": f"Q{n}?", "options": ["x", "y"]}
    for n in range(1, 26)
]
KEY = [{"number": n, "answers": ["A"]} for n in range(1, 26)]


class FakeLlm:
    def __init__(self, fail: set[int] | None = None, fail_all: bool = False) -> None:
        self.prompts: list[str] = []
        self.fail = fail or set()
        self.fail_all = fail_all
        self.lock = threading.Lock()

    def __call__(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        numbers = [int(n) for n in re.findall(r"^Question (\d+) ", prompt, re.M)]
        with self.lock:
            self.prompts.append(prompt)
        if self.fail_all or self.fail & set(numbers):
            raise LlmError("provider_error")
        return {
            "items": [
                {"number": n, "correct": f"why {n}", "options": [{"answer": "B", "reason": f"not B {n}"}]}
                for n in numbers
            ]
        }


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


@pytest.fixture(scope="module")
def test_id(h: Harness) -> str:
    _, tid, _ = typed_test(h, "xw-t@test.local", QUESTIONS, KEY, body="Secret passage text.")
    h.owner_rows("update tests set title = 'TITLE-SHOULD-NOT-LEAK' where id = %s", (tid,))
    return tid


@pytest.fixture(autouse=True)
def clean(h: Harness) -> None:
    h.owner_rows("delete from explain_jobs")
    h.owner_rows("delete from keys.question_explanations")


def rows(h: Harness, tid: str) -> list[dict[str, Any]]:
    return h.owner_rows(
        "select q.number, e.correct, e.options, e.source from keys.question_explanations e"
        " join questions q on q.id = e.question_id where e.test_id = %s order by q.number",
        (tid,),
    )


def job_state(h: Harness, tid: str) -> str:
    return str(h.owner_rows("select state from explain_jobs where test_id = %s", (tid,))[0]["state"])


def test_job_writes_explanations_and_finishes(h: Harness, test_id: str) -> None:
    call(h, "select app.explain_enqueue(%s)", test_id)
    llm = FakeLlm()
    assert run_once(h.db.app_pool, llm, Clock(h.now)) is True
    assert len(llm.prompts) == 2
    out = rows(h, test_id)
    assert len(out) == 25
    assert out[0]["correct"] == "why 1" and out[0]["options"] == {"b": "not B 1"}
    assert job_state(h, test_id) == "done"
    assert run_once(h.db.app_pool, llm, Clock(h.now)) is False


def test_second_run_skips_fresh_rows(h: Harness, test_id: str) -> None:
    call(h, "select app.explain_enqueue(%s)", test_id)
    run_once(h.db.app_pool, FakeLlm(), Clock(h.now))
    call(h, "select app.explain_enqueue(%s)", test_id)
    llm = FakeLlm()
    run_once(h.db.app_pool, llm, Clock(h.now))
    assert llm.prompts == []
    assert h.owner_rows("select count(*) as n from explain_jobs where state = 'done'")[0]["n"] == 2


def test_teacher_row_not_overwritten(h: Harness, test_id: str) -> None:
    call(h, "select app.explain_enqueue(%s)", test_id)
    run_once(h.db.app_pool, FakeLlm(), Clock(h.now))
    h.owner_rows(
        "update keys.question_explanations set source = 'teacher', correct = 'mine', content_hash = 'old'"
        " where question_id = (select id from questions where test_id = %s and number = 1)",
        (test_id,),
    )
    call(h, "select app.explain_enqueue(%s)", test_id)
    llm = FakeLlm()
    run_once(h.db.app_pool, llm, Clock(h.now))
    assert llm.prompts == []
    assert rows(h, test_id)[0]["correct"] == "mine"


def test_partial_batch_failure_keeps_others(h: Harness, test_id: str) -> None:
    call(h, "select app.explain_enqueue(%s)", test_id)
    run_once(h.db.app_pool, FakeLlm(fail={21}), Clock(h.now))
    assert len(rows(h, test_id)) == 20
    assert job_state(h, test_id) == "queued"  # five are missing, so the job is not done (#209)


def asked(llm: FakeLlm) -> list[list[int]]:
    return [[int(n) for n in re.findall(r"^Question (\d+) ", p, re.M)] for p in llm.prompts]


class Cut(FakeLlm):
    """Writes the first `writes` questions of what it is asked, the last one only in part."""

    def __init__(self, writes: int) -> None:
        super().__init__()
        self.writes = writes

    def __call__(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        reply = super().__call__(prompt, schema)
        raise LlmCut({"items": reply["items"][: self.writes]})


def cut_test(h: Harness, email: str) -> str:
    """One passage with ten questions, waiting to be explained."""
    _, tid, _ = typed_test(h, email, QUESTIONS[:10], KEY[:10])
    call(h, "select app.explain_enqueue(%s)", tid)
    return tid


def test_what_a_cut_reply_lacks_is_asked_for_in_the_same_job(h: Harness) -> None:
    tid = cut_test(h, "xw-c1@test.local")
    first, again = Cut(writes=7), FakeLlm()
    run_once(h.db.app_pool, first, Clock(h.now), again)
    # The seventh may be half an explanation. The six before it are not paid for twice.
    assert (asked(first), asked(again)) == ([list(range(1, 11))], [[7, 8, 9, 10]])
    assert [r["number"] for r in rows(h, tid)] == list(range(1, 11))
    assert job_state(h, tid) == "done"


def test_a_cut_reply_that_breaks_the_reader_costs_only_its_own_group(h: Harness, test_id: str) -> None:
    call(h, "select app.explain_enqueue(%s)", test_id)

    def broken(prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        if "Question 21 " in prompt:
            raise LlmCut(None)  # type: ignore[arg-type]
        return FakeLlm()(prompt, schema)

    assert run_once(h.db.app_pool, broken, Clock(h.now))
    assert (len(rows(h, test_id)), job_state(h, test_id)) == (20, "queued")


def test_a_question_left_out_of_a_whole_reply_is_asked_for_again_too(h: Harness) -> None:
    tid = cut_test(h, "xw-c2@test.local")
    again = FakeLlm()

    def forgetful(prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        return {"items": FakeLlm()(prompt, schema)["items"][:9]}

    run_once(h.db.app_pool, forgetful, Clock(h.now), again)
    assert (asked(again), len(rows(h, tid)), job_state(h, tid)) == ([[10]], 10, "done")


def test_a_job_that_still_lacks_some_keeps_the_rest_tries_later_and_ends_as_failed(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    tid = cut_test(h, "xw-c3@test.local")
    clock, first, again = Clock(h.now), Cut(writes=2), Cut(writes=2)

    def job() -> tuple[Any, ...]:
        [row] = h.owner_rows("select * from explain_jobs where test_id = %s", (tid,))
        return row["state"], row["error_code"], row["lease_until"], row["finished_at"]

    seen = []
    for wait in (0, 61, 301):
        clock.at += timedelta(seconds=wait)
        assert run_once(h.db.app_pool, first, clock, again)
        seen.append((job(), len(rows(h, tid))))
    assert seen == [
        (("queued", "bad_reply", h.now + timedelta(seconds=60), None), 2),
        (("queued", "bad_reply", h.now + timedelta(seconds=361), None), 4),
        (("failed", "bad_reply", None, h.now + timedelta(seconds=362)), 6),
    ]
    assert run_once(h.db.app_pool, first, clock, again) is False  # two calls a try, three tries, no more
    assert [len(numbers) for numbers in asked(first)] == [10, 8, 6]
    assert [len(numbers) for numbers in asked(again)] == [9, 7, 5]
    assert [m.split(": ")[1] for m in caplog.messages] == [
        f"bad_reply, {n} questions still without an explanation" for n in (8, 6, 4)
    ]


def test_a_key_changed_during_the_last_incomplete_try_is_queued(h: Harness) -> None:
    tid = cut_test(h, "xw-c4@test.local")
    h.owner_rows("update explain_jobs set attempts = 2 where test_id = %s", (tid,))
    again = During(lambda: new_key(h, tid, {1: ["B"]}), fail_all=True)
    run_once(h.db.app_pool, Cut(writes=5), Clock(h.now), again)
    assert job_states(h, tid) == ["failed", "queued"]
    assert accepted(h, tid) == dict.fromkeys(range(1, 5), ["A"])


def test_all_batches_fail_requeues_then_fails(h: Harness, test_id: str) -> None:
    call(h, "select app.explain_enqueue(%s)", test_id)
    clock = Clock(h.now)
    llm = FakeLlm(fail_all=True)
    assert run_once(h.db.app_pool, llm, clock)
    assert job_state(h, test_id) == "queued"
    assert run_once(h.db.app_pool, llm, clock) is False  # waits for the retry time
    for wait in (61, 301):
        clock.at += timedelta(seconds=wait)
        assert run_once(h.db.app_pool, llm, clock)
    assert job_state(h, test_id) == "failed"
    assert rows(h, test_id) == []


def test_prompt_has_no_student_or_title(h: Harness, test_id: str) -> None:
    call(h, "select app.explain_enqueue(%s)", test_id)
    llm = FakeLlm()
    run_once(h.db.app_pool, llm, Clock(h.now))
    text = "\n".join(llm.prompts)
    assert "Secret passage text." in text
    assert "TITLE-SHOULD-NOT-LEAK" not in text and "@test.local" not in text


SMALL = QUESTIONS[:3]


def small_test(h: Harness, email: str) -> str:
    """Three questions, explained once for the first key."""
    _, tid, _ = typed_test(h, email, SMALL, KEY[:3])
    call(h, "select app.explain_enqueue(%s)", tid)
    assert run_once(h.db.app_pool, FakeLlm(), Clock(h.now))
    return tid


class During(FakeLlm):
    """Runs `act` while the job is waiting for the provider."""

    def __init__(self, act: Callable[[], None], fail_all: bool = False) -> None:
        super().__init__(fail_all=fail_all)
        self.act = act

    def __call__(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        self.act()
        return super().__call__(prompt, schema)


def accepted(h: Harness, tid: str) -> dict[int, list[str]]:
    found = h.owner_rows(
        "select q.number, e.accepted from keys.question_explanations e"
        " join questions q on q.id = e.question_id where e.test_id = %s",
        (tid,),
    )
    return {r["number"]: r["accepted"] for r in found}


def job_states(h: Harness, tid: str) -> list[str]:
    found = h.owner_rows("select state from explain_jobs where test_id = %s order by state", (tid,))
    return [r["state"] for r in found]


def test_only_the_changed_question_is_rewritten(h: Harness) -> None:
    tid = small_test(h, "xw-t1@test.local")
    assert accepted(h, tid) == {1: ["A"], 2: ["A"], 3: ["A"]}
    new_key(h, tid, {2: ["B"]})
    call(h, "select app.explain_enqueue(%s)", tid)
    llm = FakeLlm()
    run_once(h.db.app_pool, llm, Clock(h.now))
    assert re.findall(r"^Question (\d+) ", "\n".join(llm.prompts), re.M) == ["2"]
    assert accepted(h, tid) == {1: ["A"], 2: ["B"], 3: ["A"]}
    assert job_states(h, tid) == ["done", "done"]


def test_reordered_answers_are_not_rewritten(h: Harness) -> None:
    question = [{"number": 1, "questionType": "short_answer", "prompt": "Name it", "options": []}]
    _, tid, _ = typed_test(h, "xw-t2@test.local", question, [{"number": 1, "answers": ["x", "y"]}])
    call(h, "select app.explain_enqueue(%s)", tid)
    # Reordered while the job runs, then again with a job of its own: neither is a change.
    run_once(h.db.app_pool, During(lambda: new_key(h, tid, {1: ["y", "x"]})), Clock(h.now))
    assert job_states(h, tid) == ["done"]
    call(h, "select app.explain_enqueue(%s)", tid)
    llm = FakeLlm()
    run_once(h.db.app_pool, llm, Clock(h.now))
    assert llm.prompts == []


def test_key_changed_while_job_runs_queues_the_next_job(h: Harness) -> None:
    _, tid, _ = typed_test(h, "xw-t3@test.local", SMALL, KEY[:3])
    call(h, "select app.explain_enqueue(%s)", tid)
    run_once(h.db.app_pool, During(lambda: new_key(h, tid, {1: ["B"]})), Clock(h.now))
    assert accepted(h, tid)[1] == ["A"]  # what the text was written for, so readers do not see it
    assert job_states(h, tid) == ["done", "queued"]
    llm = FakeLlm()
    assert run_once(h.db.app_pool, llm, Clock(h.now))
    assert re.findall(r"^Question (\d+) ", "\n".join(llm.prompts), re.M) == ["1"]
    assert accepted(h, tid)[1] == ["B"]
    assert job_states(h, tid) == ["done", "done"]


def test_change_to_a_question_the_job_did_not_need_is_queued(h: Harness) -> None:
    tid = small_test(h, "xw-t4@test.local")
    new_key(h, tid, {1: ["B"]})
    call(h, "select app.explain_enqueue(%s)", tid)
    # Question 3 was fresh when the job started, so the job never sent it.
    run_once(h.db.app_pool, During(lambda: new_key(h, tid, {3: ["B"]})), Clock(h.now))
    assert job_states(h, tid) == ["done", "done", "queued"]


def test_key_changed_during_the_last_failed_try_is_queued(h: Harness) -> None:
    _, tid, _ = typed_test(h, "xw-t5@test.local", SMALL, KEY[:3])
    call(h, "select app.explain_enqueue(%s)", tid)
    h.owner_rows("update explain_jobs set attempts = 2 where test_id = %s", (tid,))
    run_once(h.db.app_pool, During(lambda: new_key(h, tid, {1: ["B"]}), fail_all=True), Clock(h.now))
    assert job_states(h, tid) == ["failed", "queued"]


def test_unanswered_question_or_draft_key_queues_nothing(h: Harness, test_id: str) -> None:
    call(h, "select app.explain_enqueue(%s)", test_id)
    llm = During(lambda: None)
    llm.fail = {21}
    run_once(h.db.app_pool, llm, Clock(h.now))
    assert job_states(h, test_id) == ["queued"]  # the same job, for its next try
    h.owner_rows("delete from explain_jobs")
    _, tid, _ = typed_test(h, "xw-t6@test.local", SMALL, KEY[:3])
    call(h, "select app.explain_enqueue(%s)", tid)
    run_once(h.db.app_pool, During(lambda: new_key(h, tid, {1: ["B"]}, approved=False)), Clock(h.now))
    assert job_states(h, tid) == ["done"]


def test_teacher_text_for_the_old_key_is_kept_and_not_requeued(h: Harness) -> None:
    tid = small_test(h, "xw-t7@test.local")
    h.owner_rows(
        "update keys.question_explanations set source = 'teacher', correct = 'mine'"
        " where question_id = (select id from questions where test_id = %s and number = 1)",
        (tid,),
    )
    new_key(h, tid, {1: ["B"], 2: ["B"]})
    call(h, "select app.explain_enqueue(%s)", tid)
    run_once(h.db.app_pool, During(lambda: new_key(h, tid, {1: ["C"]})), Clock(h.now))
    assert rows(h, tid)[0]["correct"] == "mine" and accepted(h, tid)[1] == ["A"]
    assert job_states(h, tid) == ["done", "done"]


@pytest.mark.parametrize("fail_all", [False, True])
def test_finish_waits_for_a_key_correction_in_progress(h: Harness, fail_all: bool) -> None:
    """A correction holds the test row; the job must see its new key, not commit past it."""
    tid = small_test(h, f"xw-race-{fail_all}@test.local")
    h.owner_rows("delete from explain_jobs where test_id = %s", (tid,))
    new_key(h, tid, {1: ["C"]})
    call(h, "select app.explain_enqueue(%s)", tid)
    h.owner_rows("update explain_jobs set attempts = 2 where test_id = %s", (tid,))
    locked = threading.Event()
    threads: list[threading.Thread] = []

    def correct() -> None:
        with h.db.owner_pool.connection() as conn:
            conn.execute("select 1 from tests where id = %s for update", (tid,))
            locked.set()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                waiting = h.owner_rows(
                    "select 1 from pg_stat_activity where datname = current_database()"
                    " and wait_event_type = 'Lock'"
                )
                if waiting:
                    break
                time.sleep(0.02)
            new_key(h, tid, {1: ["B"]}, conn=conn)

    def start() -> None:
        threads.append(threading.Thread(target=correct))
        threads[0].start()
        assert locked.wait(5)

    run_once(h.db.app_pool, During(start, fail_all), Clock(h.now))
    threads[0].join()
    assert job_states(h, tid) == ["failed" if fail_all else "done", "queued"]
