import json
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from m3_helpers import StudentRef, publish_test
from test_attempts import enter, item, save, submit_with
from test_explain_db import MCQ, MCQ_KEY, assign, new_key, typed_test

from conftest import Harness
from npa_api.tutoring.domain.explanations import Item, content_hash
from npa_api.worker import explain_once

TWO = [*MCQ, {"number": 2, "questionType": "multiple_choice", "prompt": "Pick two", "options": ["c", "d"]}]
TWO_KEY = [*MCQ_KEY, {"number": 2, "answers": ["A"]}]


@pytest.fixture(autouse=True)
def clean(h: Harness) -> None:
    h.owner_rows("delete from explain_jobs")


def submit(h: Harness, student: StudentRef, asg: str, answers: dict[int, str]) -> str:
    with h.later(hours=2):
        attempt, token = enter(h, student, asg)
        for seq, (n, v) in enumerate(answers.items(), 1):
            assert save(h, student, attempt, token, item(n, v, seq)).status == 200
        assert submit_with(h, student, attempt, token).status == 200
    return attempt


def review(h: Harness, student: StudentRef, attempt: str) -> Any:
    with h.later(hours=3):
        res = h.call(student.cookie, "GET", f"/api/attempts/{attempt}/review")
    assert res.status == 200 and res.headers["cache-control"] == "no-store"
    return res.json


def explain(
    h: Harness, tid: str, number: int, correct: str, options: dict[str, str], source: str = "ai"
) -> None:
    """An explanation written for the key approved right now."""
    h.owner_rows(
        """insert into keys.question_explanations
             (question_id, test_id, teacher_id, content_hash, correct, options, source, accepted)
           select q.id, q.test_id, q.teacher_id, 'h', %s, %s, %s, i.answers
           from questions q join keys.answer_key_versions v on v.test_id = q.test_id
           join keys.answer_key_items i on i.version_id = v.id and i.question_number = q.number
           where q.test_id = %s and q.number = %s and v.approved_at is not null
           order by v.version desc limit 1""",
        (correct, json.dumps(options), source, tid, number),
    )


def states(body: Any) -> list[str]:
    return [q["explanationState"] for q in body["items"]]


def job_finished(h: Harness, tid: str) -> None:
    """The test's job ended ten minutes before the review is read, so the cooldown holds."""
    h.owner_rows(
        "update explain_jobs set state = 'done', created_at = %s where test_id = %s",
        (h.now + timedelta(hours=3, minutes=-10), tid),
    )


def active_jobs(h: Harness, tid: str) -> int:
    rows = h.owner_rows(
        "select count(*) as n from explain_jobs where test_id = %s and state in ('queued', 'running')", (tid,)
    )
    return int(rows[0]["n"])


def test_assigning_enqueues_once(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t1@test.local", MCQ, MCQ_KEY)
    assign(h, cookie, tid)
    assign(h, cookie, tid)
    assert active_jobs(h, tid) == 1


def test_review_hidden_until_released(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t2@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid, students=2, mode="exam", releasePolicy="after_last")
    explain(h, tid, 1, "SECRET-WHY", {"a": "SECRET-A"})
    attempt = submit(h, students[0], asg, {1: "A"})
    body = review(h, students[0], attempt)
    assert body["released"] is False and "items" not in body
    assert "SECRET" not in json.dumps(body) and "Pick one" not in json.dumps(body)


def test_review_ready_with_chosen_reason(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t3@test.local", TWO, TWO_KEY)
    asg, students = assign(h, cookie, tid)
    h.owner_rows("delete from explain_jobs")
    explain(h, tid, 1, "vì B đúng", {"a": "vì A sai"})
    explain(h, tid, 2, "vì A đúng", {"b": "vì B sai"})
    attempt = submit(h, students[0], asg, {1: "A", 2: "a"})
    body = review(h, students[0], attempt)
    one, two = body["items"]
    assert one["prompt"] == "Pick one" and one["options"] == ["a1", "b1"] and one["sectionTitle"] == "Bài 1"
    assert (one["answer"], one["correct"], one["key"]) == ("A", False, ["B"])
    assert one["explanationState"] == "ready"
    assert one["explanation"] == {"correct": "vì B đúng", "chosen": "vì A sai"}
    assert two["correct"] is True and two["explanation"] == {"correct": "vì A đúng", "chosen": None}
    assert active_jobs(h, tid) == 0


def test_review_pending_while_job_active(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t4@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid)
    attempt = submit(h, students[0], asg, {1: "A"})
    q = review(h, students[0], attempt)["items"][0]
    assert q["explanationState"] == "pending" and q["explanation"] is None


def test_review_none_after_failed_job_requeues(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t5@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid)
    h.owner_rows("update explain_jobs set state = 'failed', created_at = %s where test_id = %s", (h.now, tid))
    attempt = submit(h, students[0], asg, {1: "A"})
    assert review(h, students[0], attempt)["items"][0]["explanationState"] == "pending"
    assert active_jobs(h, tid) == 1


def test_question_without_prompt_is_none(h: Harness) -> None:
    h.create_user("xr-t6@test.local", "teacher")
    cookie = h.login("xr-t6@test.local")
    tid = publish_test(h, cookie, answers={1: ["alpha"]})  # a PDF test: no prompt text
    asg, students = assign(h, cookie, tid)
    h.owner_rows("delete from explain_jobs")
    attempt = submit(h, students[0], asg, {1: "beta"})
    q = review(h, students[0], attempt)["items"][0]
    assert q["explanationState"] == "none" and q["prompt"] == ""
    assert active_jobs(h, tid) == 0


def test_other_student_gets_404(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t7@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid, students=2)
    attempt = submit(h, students[0], asg, {1: "A"})
    with h.later(hours=3):
        assert h.call(students[1].cookie, "GET", f"/api/attempts/{attempt}/review").status == 404


def test_teacher_sees_review(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t8@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid)
    attempt = submit(h, students[0], asg, {1: "A"})
    with h.later(hours=3):
        res = h.call(cookie, "GET", f"/api/attempts/{attempt}/review")
    assert res.status == 200 and res.json["items"][0]["answer"] == "A"


def test_review_does_not_requeue_within_cooldown(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t9@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid)
    # The worker finished 10 minutes before the student opens the page, and the LLM skipped Q1.
    h.owner_rows(
        "update explain_jobs set state = 'done', created_at = %s where test_id = %s",
        (h.now + timedelta(hours=3, minutes=-10), tid),
    )
    attempt = submit(h, students[0], asg, {1: "A"})
    q = review(h, students[0], attempt)["items"][0]
    assert q["explanationState"] == "none"
    assert active_jobs(h, tid) == 0


def test_review_marks_choices(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t10@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid)
    attempt = submit(h, students[0], asg, {1: "a"})
    q = review(h, students[0], attempt)["items"][0]
    assert q["choices"] == [
        {"label": "A", "text": "a1", "mark": "wrong"},
        {"label": "B", "text": "b1", "mark": "key"},
    ]


def test_changed_answer_hides_only_that_explanation(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t11@test.local", TWO, TWO_KEY)
    asg, students = assign(h, cookie, tid)
    explain(h, tid, 1, "OLD-ONE", {"a": "OLD-A"})
    explain(h, tid, 2, "why two", {})
    attempt = submit(h, students[0], asg, {1: "A", 2: "A"})
    job_finished(h, tid)
    new_key(h, tid, {1: ["A"]})
    body = review(h, students[0], attempt)
    assert states(body) == ["none", "ready"]
    assert "OLD" not in json.dumps(body) and body["items"][1]["explanation"]["correct"] == "why two"
    for state in ("queued", "running"):
        h.owner_rows("update explain_jobs set state = %s where test_id = %s", (state, tid))
        body = review(h, students[0], attempt)
        assert states(body) == ["pending", "ready"] and "OLD" not in json.dumps(body)


def test_changed_answer_requeues_after_cooldown(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t12@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid)
    h.owner_rows("delete from explain_jobs")
    explain(h, tid, 1, "OLD", {})
    attempt = submit(h, students[0], asg, {1: "A"})
    new_key(h, tid, {1: ["A"]})
    assert states(review(h, students[0], attempt)) == ["pending"]
    assert active_jobs(h, tid) == 1


@pytest.mark.parametrize("change", ["reordered", "unapproved"])
def test_same_approved_answers_keep_the_explanation(h: Harness, change: str) -> None:
    key = [{"number": 1, "answers": ["B", "b1"]}]
    question = [{"number": 1, "questionType": "short_answer", "prompt": "Name it", "options": []}]
    cookie, tid, _ = typed_test(h, f"xr-{change}@test.local", question, key)
    asg, students = assign(h, cookie, tid)
    h.owner_rows("delete from explain_jobs")
    explain(h, tid, 1, "still right", {})
    attempt = submit(h, students[0], asg, {1: "A"})
    if change == "reordered":
        new_key(h, tid, {1: ["b1", "B"]})
    else:
        new_key(h, tid, {1: ["other"]}, approved=False)
    assert states(review(h, students[0], attempt)) == ["ready"]
    assert active_jobs(h, tid) == 0


def test_accepted_variant_added_or_removed_hides_the_explanation(h: Harness) -> None:
    question = [{"number": 1, "questionType": "short_answer", "prompt": "Name it", "options": []}]
    cookie, tid, _ = typed_test(h, "xr-t13@test.local", question, [{"number": 1, "answers": ["x", "y"]}])
    asg, students = assign(h, cookie, tid)
    explain(h, tid, 1, "OLD", {})
    attempt = submit(h, students[0], asg, {1: "z"})
    job_finished(h, tid)
    for answers in (["x"], ["x", "y", "w"]):
        new_key(h, tid, {1: answers})
        assert states(review(h, students[0], attempt)) == ["none"]


def test_teacher_explanation_for_the_old_key_is_hidden(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t14@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid)
    explain(h, tid, 1, "teacher words", {}, source="teacher")
    attempt = submit(h, students[0], asg, {1: "A"})
    job_finished(h, tid)
    assert states(review(h, students[0], attempt)) == ["ready"]
    new_key(h, tid, {1: ["A"]})
    assert states(review(h, students[0], attempt)) == ["none"]


def test_changed_answer_reveals_nothing_before_release(h: Harness) -> None:
    cookie, tid, _ = typed_test(h, "xr-t15@test.local", MCQ, MCQ_KEY)
    asg, students = assign(h, cookie, tid, students=2, mode="exam", releasePolicy="after_last")
    explain(h, tid, 1, "SECRET-WHY", {"a": "SECRET-A"})
    attempt = submit(h, students[0], asg, {1: "A"})
    before = review(h, students[0], attempt)
    new_key(h, tid, {1: ["A"]})
    assert before["released"] is False and review(h, students[0], attempt) == before


def test_a_dropped_explanation_is_written_again_after_the_cooldown(h: Harness) -> None:
    """Only that one is asked for. Texts stored before, and the teacher's, stay even with a false quote."""
    three = [*TWO, {"number": 3, "questionType": "short_answer", "prompt": "Name it", "options": []}]
    cookie, tid, _ = typed_test(h, "xr-t30@test.local", three, [*TWO_KEY, {"number": 3, "answers": ["wax"]}])
    asg, students = assign(h, cookie, tid)
    explain(h, tid, 2, 'cũ "words that nobody ever wrote"', {})
    h.owner_rows(
        "update keys.question_explanations e set content_hash = %s from questions q"
        " where q.id = e.question_id and q.number = 2 and e.test_id = %s",
        (content_hash(Item(uuid4(), 2, "multiple_choice", "Pick two", ["c", "d"], ["A"], "Passage.")), tid),
    )
    explain(h, tid, 3, 'thầy "words that nobody ever wrote"', {}, source="teacher")
    prompts: list[str] = []

    def llm(prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        prompts.append(prompt)
        text = 'Bài viết "bees always sleep in winter".' if len(prompts) <= 2 else "Vì B đúng."
        return {"items": [{"number": 1, "correct": text, "options": []}]}

    def write() -> bool:
        return explain_once(h.db.app_pool, llm, lambda: h.now)

    assert write()
    assert len(prompts) == 2  # asked for again at once, and dropped again
    attempt = submit(h, students[0], asg, {1: "A"})
    job_finished(h, tid)
    assert states(review(h, students[0], attempt)) == ["none", "ready", "ready"]
    assert not write()  # within the hour nothing is asked

    h.owner_rows("update explain_jobs set created_at = %s where test_id = %s", (h.now, tid))
    assert states(review(h, students[0], attempt)) == ["pending", "ready", "ready"]
    assert write()
    texts = [i["explanation"]["correct"] for i in review(h, students[0], attempt)["items"]]
    assert texts[0] == "Vì B đúng."
    assert all("words that nobody ever wrote" in t for t in texts[1:])
    assert len(prompts) == 3 and all("Pick two" not in p and "Name it" not in p for p in prompts)
