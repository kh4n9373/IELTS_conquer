from datetime import UTC, datetime, timedelta

import pytest
from m3_helpers import make_class_with_students, publish_test
from test_attempts import enter, item, save, submit_with
from test_error_causes import tag, untag
from test_explain_db import MCQ, MCQ_KEY, assign, new_key, typed_test
from test_explain_review import explain
from test_key_corrections import World

from conftest import Harness
from npa_api.review.domain.stats import Graded, Item, Question, Save, build_stats

T0 = datetime(2026, 11, 25, 9, tzinfo=UTC)
KEY = ["B", "A", "C", "D"]
OPTS = ["one", "two", "three", "four"]


def mcq(n: int, topic: str) -> Question:
    return Question(
        n, "multiple_choice", f"Q{n}", OPTS, topic, explanation=f"why {n}", explanation_source="ai"
    )


QUESTIONS = [mcq(1, "Tenses"), mcq(2, "Tenses"), mcq(3, "Conditionals"), mcq(4, "Conditionals")]


def student(
    sid: str,
    picks: str,
    *,
    flags: tuple[int, ...] = (),
    gap: int = 60,
    used: int | None = None,
    causes: dict[int, str] | None = None,
) -> Graded:
    items, saves = {}, {}
    for i, p in enumerate(picks, 1):
        given = None if p == "-" else p
        items[i] = Item(given, given == KEY[i - 1], [KEY[i - 1]])
        if given:
            saves[i] = Save(T0 + timedelta(seconds=gap * i), i in flags)
    correct = sum(it.correct for it in items.values())
    end = T0 + timedelta(seconds=used if used is not None else gap * len(picks))
    return Graded(
        sid, sid.title(), f"att-{sid}", T0, end, correct, 4, correct * 25, None, items, saves, causes or {}
    )


@pytest.fixture
def stats() -> dict:
    return build_stats(
        QUESTIONS,
        [
            student("ann", "BACC", flags=(4,)),  # 3/4, wrong on 4 with C
            student("bob", "BAAC", flags=(3,), gap=90),  # 2/4, shares C on 4
            student("cat", "BC--", gap=280, used=595),  # 1/4, ran out of time
        ],
        600,
    )


def test_question_percent_choices_and_trap(stats: dict) -> None:
    q4 = stats["questions"][3]
    assert q4["percent"] == 0
    assert q4["trap"] == {"value": "C", "count": 2}
    by_value = {c["value"]: c for c in q4["choices"]}
    assert by_value["D"]["isKey"] and by_value["D"]["count"] == 0
    assert by_value["C"]["students"] == ["Ann", "Bob"]
    assert q4["blank"] == ["Cat"]
    assert stats["questions"][0]["percent"] == 100
    assert stats["questions"][0]["explanation"] == {"text": "why 1", "source": "ai"}


def test_students_ranked_with_topics_and_mistake_kinds(stats: dict) -> None:
    names = [s["name"] for s in stats["students"]]
    assert names == ["Ann", "Bob", "Cat"]
    ann, bob, cat = stats["students"]
    assert ann["rank"] == 1 and cat["rank"] == 3
    assert ann["topics"] == [100, 50]
    assert cat["topics"] == [50, 0]
    assert ann["mistakes"] == {"shared": 1, "own": 0, "blank": 0}
    assert bob["mistakes"] == {"shared": 2, "own": 0, "blank": 0}
    assert cat["mistakes"] == {"shared": 0, "own": 1, "blank": 2}
    assert [a["othersMissed"] for a in ann["answers"]] == [0, 1, 2, 2]
    assert cat["trailingBlank"] == 2


def test_time_is_estimated_from_save_gaps(stats: dict) -> None:
    bob = stats["students"][1]
    assert [a["seconds"] for a in bob["answers"]] == [90, 90, 90, 90]
    assert bob["pace"] == [[0, 0], [90, 1], [180, 2], [270, 3], [360, 4]]
    assert stats["questions"][0]["avgSeconds"] == round((60 + 90 + 280) / 3)


def test_summary_insights(stats: dict) -> None:
    s = stats["summary"]
    assert s["mean"] == 2.0 and s["median"] == 2
    assert s["best"] == {"name": "Ann", "correct": 3}
    assert s["strongTopic"] == {"name": "Tenses", "percent": 83}
    assert s["weakTopic"] == {"name": "Conditionals", "percent": 17}
    assert s["topTrap"] == {"number": 4, "value": "C", "count": 2, "key": ["D"]}
    assert s["outOfTime"] == [{"name": "Cat", "blank": 2, "seconds": 595}]
    assert (s["flagTotal"], s["flagCorrect"]) == (2, 0)
    assert s["allCorrect"] == 1 and s["allWrong"] == 1


def test_discrimination_and_free_text_groups() -> None:
    q = Question(1, "short_answer", "", [], "Vocab")
    out = build_stats(
        [q],
        [
            Graded("a", "A", "1", T0, T0, 1, 1, 100, None, {1: Item("river", True, ["river"])}),
            Graded("b", "B", "2", T0, T0, 0, 1, 0, None, {1: Item("lake ", False, ["river"])}),
            Graded("c", "C", "3", T0, T0, 0, 1, 0, None, {1: Item("Lake", False, ["river"])}),
        ],
        600,
    )
    q1 = out["questions"][0]
    assert q1["discrimination"] == "good"
    assert [(c["value"], c["count"], c["isKey"]) for c in q1["choices"]] == [
        ("river", 1, True),
        ("lake", 2, False),
    ]
    assert q1["trap"] == {"value": "lake", "count": 2}


def test_no_graded_attempts() -> None:
    out = build_stats(QUESTIONS, [], 600)
    assert out["graded"] == 0 and out["summary"] is None and out["students"] == []


def test_stats_endpoint(h: Harness) -> None:
    h.create_user("stats-teacher@test.local", "teacher")
    teacher = h.login("stats-teacher@test.local")
    test_id = publish_test(h, teacher, answers={1: ["alpha"], 2: ["beta"]})
    # Units must not become the topic: stats group by passage (S15).
    h.owner_rows("update sections set units_primary = '{Unit 3}' where test_id = %s", (test_id,))
    class_id, students = make_class_with_students(h, teacher, 3)
    res = h.call(
        teacher,
        "POST",
        "/api/assignments",
        {
            "testId": test_id,
            "classId": class_id,
            "opensAt": "2026-11-22T04:00:00Z",
            "dueAt": "2026-11-23T04:00:00Z",
            "maxAttempts": 1,
            "mode": "exam",
        },
    )
    assert res.status == 201
    aid = res.json["id"]
    with h.later(hours=2):
        for s, values in zip(students[:2], (["alpha", "beta"], ["alpha", "gamma"]), strict=True):
            attempt, token = enter(h, s, aid)
            for n, v in enumerate(values, 1):
                assert save(h, s, attempt, token, item(n, v, n, marked=n == 2)).status == 200
            assert submit_with(h, s, attempt, token).status == 200
    with h.later(hours=3):
        out = h.call(teacher, "GET", f"/api/assignments/{aid}/stats")
    assert out.status == 200
    body = out.json
    assert body["graded"] == 2 and body["total"] == 2
    assert [q["percent"] for q in body["questions"]] == [100, 50]
    assert [s["correct"] for s in body["students"]] == [2, 1]
    assert body["summary"]["flagTotal"] == 2 and body["summary"]["flagCorrect"] == 1
    assert body["topics"][0]["name"] == "Passage 1"
    assert h.call(students[0].cookie, "GET", f"/api/assignments/{aid}/stats").status in (403, 404)


def test_s12_pilot_groups_show_x_of_y() -> None:
    kinds = ["matching_headings"] * 20 + ["note_completion"] * 10 + ["multiple_choice"] * 6 + ["tfng"] * 4
    qs = [Question(n, t, "", [], "Passage") for n, t in enumerate(kinds, 1)]
    right = set(range(1, 16)) | set(range(21, 26)) | {31, 32, 33} | {37}  # 15, 5, 3, 1
    items = {n: Item("x" if n in right else "y", n in right, ["x"]) for n in range(1, 41)}
    out = build_stats(qs, [Graded("a", "A", "1", T0, T0, len(right), 40, 60, None, items)], 3600)
    assert [(g["group"], g["total"]) for g in out["groups"]] == [
        ("matching", 20),
        ("completion", 10),
        ("multiple_choice", 6),
        ("tfng", 4),
    ]
    assert out["students"][0]["groups"] == [15, 5, 3, 1]
    assert [g["percent"] for g in out["groups"]] == [75, 50, 50, 25]


def test_s7_small_group_is_not_enough_data() -> None:
    out = build_stats(QUESTIONS[:3], [student("ann", "BAC")], 600)
    [group] = out["groups"]
    assert group["total"] == 3 and group["enoughData"] is False


def test_s12_group_mean_correct_is_exact_not_from_rounded_percent() -> None:
    qs = [Question(n, "matching_headings", "", [], "Passage") for n in range(1, 21)]

    def got(sid: str, k: int) -> Graded:
        items = {n: Item("x" if n <= k else "y", n <= k, ["x"]) for n in range(1, 21)}
        return Graded(sid, sid, sid, T0, T0, k, 20, k * 5, None, items)

    [group] = build_stats(qs, [got("a", 13), got("b", 14)], 3600)["groups"]
    assert group["meanCorrect"] == 13.5  # percent rounds to 68, which would give 13.6


def test_s7_threshold_comes_from_the_api() -> None:
    assert build_stats(QUESTIONS[:3], [student("ann", "BAC")], 600)["minGroupQuestions"] == 5


@pytest.mark.parametrize("source", ["ai", "teacher"])
def test_stats_hide_an_explanation_for_the_old_key(h: Harness, source: str) -> None:
    two = [*MCQ, {**MCQ[0], "number": 2}]
    cookie, tid, _ = typed_test(
        h, f"stats-old-{source}@test.local", two, [*MCQ_KEY, {"number": 2, "answers": ["B"]}]
    )
    aid, _ = assign(h, cookie, tid)
    explain(h, tid, 1, "OLD", {}, source)
    explain(h, tid, 2, "why two", {}, source)

    def shown() -> list[str | None]:
        out = h.call(cookie, "GET", f"/api/assignments/{aid}/stats")
        assert out.status == 200
        return [q["explanation"] and q["explanation"]["text"] for q in out.json["questions"]]

    new_key(h, tid, {1: ["A"]}, approved=False)
    assert shown() == ["OLD", "why two"]
    h.owner_rows(
        "update keys.answer_key_versions set approved_at = now(), approved_by = teacher_id"
        " where test_id = %s and approved_at is null",
        (tid,),
    )
    assert shown() == [None, "why two"]


# Wrong answers by cause (RDG-07)


def counts(out: dict) -> dict[str, int]:
    return {i["cause"]: i["count"] for i in out["causes"]["items"]}


def test_causes_count_each_tagged_wrong_answer_once() -> None:
    out = build_stats(
        QUESTIONS,
        [
            student("ann", "BACC", causes={4: "trap"}),  # wrong on 4
            student("bob", "BAAC", causes={3: "trap", 4: "trap"}),  # wrong on 3 and 4
            student("cat", "BC--", causes={3: "time"}),  # wrong on 2, blank on 3 and 4
        ],
        600,
    )
    assert out["causes"] == {
        "wrong": 6,  # blanks included
        "tagged": 4,
        "items": [
            {
                "cause": "trap",
                "count": 3,
                "students": [
                    {"id": "bob", "name": "Bob", "questions": [3, 4]},
                    {"id": "ann", "name": "Ann", "questions": [4]},
                ],
            },
            {"cause": "time", "count": 1, "students": [{"id": "cat", "name": "Cat", "questions": [3]}]},
        ],
    }
    assert {s["id"]: s["untagged"] for s in out["students"]} == {"ann": 0, "bob": 0, "cat": 2}


def test_a_cause_kept_on_a_right_answer_is_not_counted() -> None:
    out = build_stats(QUESTIONS, [student("ann", "BACC", causes={1: "trap", 4: "grammar"})], 600)
    assert (out["causes"]["wrong"], out["causes"]["tagged"], counts(out)) == (1, 1, {"grammar": 1})


def test_equal_causes_keep_the_fixed_order_and_every_student_is_listed_by_name() -> None:
    tags = {1: "spelling", 2: "time", 3: "paraphrase", 4: "vocabulary"}
    out = build_stats(QUESTIONS, [student(s, "----", causes=tags) for s in ("eve", "dan", "bob", "ann")], 600)
    assert list(counts(out)) == ["vocabulary", "paraphrase", "time", "spelling"]
    assert [s["name"] for s in out["causes"]["items"][0]["students"]] == ["Ann", "Bob", "Dan", "Eve"]


def test_causes_with_nothing_tagged_and_nothing_wrong() -> None:
    assert build_stats(QUESTIONS, [student("ann", "BACC")], 600)["causes"] == {
        "wrong": 1,
        "tagged": 0,
        "items": [],
    }
    for graded in ([student("ann", "BACD", causes={1: "trap"})], []):
        assert build_stats(QUESTIONS, graded, 600)["causes"] == {"wrong": 0, "tagged": 0, "items": []}


def test_stats_endpoint_counts_causes_of_the_latest_attempt_and_grading(h: Harness) -> None:
    w = World(h, 2)
    aid = w.assign(maxAttempts=2)
    first = w.do(aid, {1: "nope"})
    assert tag(w, first, 1, "spelling", hours=2).status == 200
    second = w.do(aid, {1: "alpha", 2: "nope"})  # 2 wrong, 3 blank
    other = w.do(aid, {1: "alpha", 2: "beta", 3: "nope"}, who=1)

    def causes(cookie: str | None = None) -> tuple[int, int, dict[str, int]]:
        with h.later(hours=4):
            res = h.call(cookie or w.teacher, "GET", f"/api/assignments/{aid}/stats")
        assert res.status == 200
        wrong, tagged = res.json["causes"]["wrong"], res.json["causes"]["tagged"]
        assert sum(s["untagged"] for s in res.json["students"]) == wrong - tagged
        return wrong, tagged, counts(res.json)

    assert causes() == (3, 0, {})  # the first attempt no longer counts, nor does its cause
    assert tag(w, second, 2, "trap").status == 200 and tag(w, second, 3, "time").status == 200
    assert tag(w, other, 3, "trap").status == 200
    assert causes() == (3, 3, {"trap": 2, "time": 1})
    assert tag(w, other, 3, "time").status == 200 and untag(w, second, 3).status == 204
    assert causes() == (3, 2, {"trap": 1, "time": 1})

    # Question 2 becomes right: its stored cause no longer counts, until the key goes back.
    assert w.correct({2: ["beta", "nope"]}).status == 200
    assert causes() == (2, 1, {"time": 1})
    assert w.correct({2: ["beta"]}, base=2).status == 200
    assert causes() == (3, 2, {"trap": 1, "time": 1})

    stats = f"/api/assignments/{aid}/stats"
    assert h.call(World(h).teacher, "GET", stats).status == 404
    assert h.call(w.students[0].cookie, "GET", stats).status == 403
