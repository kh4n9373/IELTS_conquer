"""`npa-ai-gate`: the page on which the PO grades the explanations of one test. Invented content only."""

import json
import re
import stat
import subprocess
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from test_explain_db import new_key, typed_test
from test_explain_review import explain
from test_manual_tests import create

from conftest import Harness
from npa_api import cli
from npa_api.shared.infrastructure.db import Conn
from npa_api.testing import create_test_db

BODY = "Bees build hexagonal\ncells from wax. They dance to share news."
QUESTIONS = [
    {"number": 1, "questionType": "tfng", "prompt": "Bees sleep in winter.", "options": []},
    {"number": 2, "questionType": "multiple_choice", "prompt": "Pick PROMPT-TWO", "options": ["wax", "mud"]},
    {"number": 3, "questionType": "short_answer", "prompt": "Name it", "options": [], "wordLimit": 2},
]
KEY = [
    {"number": 1, "answers": ["NOT GIVEN"]},
    {"number": 2, "answers": ["A"]},
    {"number": 3, "answers": ["wax", "the wax"]},
]


@pytest.fixture(autouse=True)
def gate_dir(h: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setattr(cli, "AI_GATE_DIR", tmp_path / "exam" / "ai-gate")
    return tmp_path / "exam" / "ai-gate"


def run(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr("sys.argv", ["npa-ai-gate", *args])
    cli.ai_gate_command()


def data(html: str) -> dict[str, Any]:
    [block] = re.findall(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    out: dict[str, Any] = json.loads(block)
    return out


def make(h: Harness, monkeypatch: pytest.MonkeyPatch, gate_dir: Path, tid: str) -> dict[str, Any]:
    run(monkeypatch, tid)
    return data((gate_dir / f"{tid}.html").read_text(encoding="utf-8"))


def three(h: Harness, email: str) -> str:
    _, tid, _ = typed_test(h, email, QUESTIONS, KEY, body=BODY)
    return tid


def explain_all(h: Harness, tid: str) -> None:
    explain(h, tid, 1, 'WHY-ONE "They dance to share news".', {"true": 'NO-TRUE "bees sleep all year long"'})
    explain(h, tid, 2, "WHY-TWO", {"b": "NO-MUD"})
    explain(h, tid, 3, 'WHY-THREE "Bees build hexagonal cells"', {})


def test_every_question_is_on_the_page_as_the_student_sees_it(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = three(h, "gate-1@test.local")
    explain_all(h, tid)
    page = make(h, monkeypatch, gate_dir, tid)
    assert page["testId"] == tid and page["passages"] == [BODY]
    one, two, three_ = page["questions"]
    assert (one["number"], one["type"]) == (1, "True / False / Not Given")
    assert one["prompt"] == "Bees sleep in winter."
    assert (one["key"], one["notGiven"], one["section"], one["passage"]) == (["NOT GIVEN"], True, "Bài 1", 0)
    assert one["explanation"] == 'WHY-ONE "They dance to share news".'
    assert one["choices"] == [
        {"label": "", "text": "TRUE", "key": False, "reason": 'NO-TRUE "bees sleep all year long"'},
        {"label": "", "text": "FALSE", "key": False, "reason": None},
        {"label": "", "text": "NOT GIVEN", "key": True, "reason": None},
    ]
    assert one["quotes"] == [
        {"text": '"They dance to share news"', "real": True},
        {"text": '"bees sleep all year long"', "real": False},
    ]
    assert two["choices"] == [
        {"label": "A", "text": "wax", "key": True, "reason": None},
        {"label": "B", "text": "mud", "key": False, "reason": "NO-MUD"},
    ]
    assert (two["notGiven"], two["quotes"]) == (False, [])
    assert (three_["key"], three_["choices"]) == (["wax", "the wax"], [])
    assert three_["quotes"] == [{"text": '"Bees build hexagonal cells"', "real": True}]


def test_a_missing_and_a_stale_explanation_stay_on_the_list(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tid = three(h, "gate-2@test.local")
    explain(h, tid, 1, "OLD-ONE", {"true": "OLD-TRUE"})
    explain(h, tid, 3, "WHY-THREE", {})
    new_key(h, tid, {1: ["TRUE"], 3: ["the wax", "wax"]})  # the order of the answers does not matter
    new_key(h, tid, {3: ["mud"]}, approved=False)  # a draft counts for nothing
    page = make(h, monkeypatch, gate_dir, tid)
    assert [q["explanation"] for q in page["questions"]] == [None, None, "WHY-THREE"]
    assert page["questions"][0]["key"] == ["TRUE"]
    assert "OLD" not in json.dumps(page)
    assert "3 câu, 1 có Lời giải thích, 2 chưa có" in capsys.readouterr().out


def test_a_question_without_an_answer_or_text_is_missing(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = three(h, "gate-3@test.local")
    explain_all(h, tid)
    h.owner_rows("update keys.question_explanations set accepted = '{}' where test_id = %s", (tid,))
    new_key(h, tid, {}, approved=False)
    h.owner_rows(
        """delete from keys.answer_key_items i using keys.answer_key_versions v
           where v.id = i.version_id and v.approved_at is null and v.test_id = %s
             and i.question_number = 2""",
        (tid,),
    )
    h.owner_rows(
        "update keys.answer_key_versions set approved_at = now(), approved_by = teacher_id"
        " where test_id = %s and approved_at is null",
        (tid,),
    )
    page = make(h, monkeypatch, gate_dir, tid)
    assert [(q["number"], q["explanation"]) for q in page["questions"]] == [(1, None), (2, None), (3, None)]
    assert page["questions"][1]["key"] == []


def test_a_grade_is_dropped_only_when_its_question_changed(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = three(h, "gate-4@test.local")
    explain_all(h, tid)

    def hashes() -> list[str]:
        return [q["hash"] for q in make(h, monkeypatch, gate_dir, tid)["questions"]]

    first = hashes()
    assert len(set(first)) == 3 and hashes() == first
    h.owner_rows(
        "update keys.question_explanations set options = '{\"b\": \"NEW\"}' where correct = 'WHY-TWO'"
        " and test_id = %s",
        (tid,),
    )
    second = hashes()
    assert [a == b for a, b in zip(first, second, strict=True)] == [True, False, True]
    new_key(h, tid, {1: ["TRUE"], 3: ["the wax", "wax"]})
    third = hashes()
    assert [a == b for a, b in zip(second, third, strict=True)] == [False, True, True]


def test_a_grade_is_dropped_when_only_the_question_the_key_or_the_passage_changed(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = three(h, "gate-10@test.local")
    explain_all(h, tid)

    def kept(before: list[str]) -> tuple[list[bool], list[str]]:
        page = make(h, monkeypatch, gate_dir, tid)
        assert None not in [q["explanation"] for q in page["questions"]]
        now = [q["hash"] for q in page["questions"]]
        return [a == b for a, b in zip(before, now, strict=True)], now

    _, first = kept(["", "", ""])
    h.owner_rows("update questions set prompt = 'Bees rest.' where test_id = %s and number = 1", (tid,))
    same, second = kept(first)
    assert same == [False, True, True]
    # The AI writes the very same words again for the new key.
    new_key(h, tid, {2: ["B"]})
    h.owner_rows(
        "update keys.question_explanations set accepted = '{B}' where test_id = %s and correct = 'WHY-TWO'",
        (tid,),
    )
    same, third = kept(second)
    assert same == [True, False, True]
    # The student file is read after the test was published.
    h.owner_rows("update sections set body = body || ' More.' where test_id = %s", (tid,))
    assert kept(third)[0] == [False, False, False]


def test_a_grade_is_dropped_when_only_an_option_changed(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = three(h, "gate-20@test.local")
    explain_all(h, tid)
    before = make(h, monkeypatch, gate_dir, tid)["questions"]
    h.owner_rows(
        "update questions set options = array['wax', 'clay'] where test_id = %s and number = 2", (tid,)
    )
    after = make(h, monkeypatch, gate_dir, tid)["questions"]
    assert after[1]["choices"][1]["text"] == "clay" and after[1]["explanation"] == "WHY-TWO"
    assert [a["hash"] == b["hash"] for a, b in zip(before, after, strict=True)] == [True, False, True]


def test_an_explanation_for_an_answer_that_was_removed_is_missing(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = three(h, "gate-11@test.local")
    explain_all(h, tid)
    new_key(h, tid, {3: ["wax"]})  # "the wax" no longer counts
    page = make(h, monkeypatch, gate_dir, tid)
    assert [q["explanation"] is None for q in page["questions"]] == [False, False, True]


def test_an_explanation_for_an_empty_answer_is_missing(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tid = three(h, "gate-12@test.local")
    explain_all(h, tid)
    new_key(h, tid, {2: []})
    h.owner_rows(
        "update keys.question_explanations set accepted = '{}' where test_id = %s and correct = 'WHY-TWO'",
        (tid,),
    )
    page = make(h, monkeypatch, gate_dir, tid)
    assert [q["explanation"] is None for q in page["questions"]] == [False, True, False]


def test_text_cannot_leave_the_data_block(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nasty = "</script><script>alert(1)</script><!-- <b>x</b> \u2028 &amp;"
    question = {"number": 1, "questionType": "multiple_choice", "prompt": nasty, "options": [nasty, "b"]}
    _, tid, _ = typed_test(h, "gate-5@test.local", [question], [{"number": 1, "answers": ["B"]}], body=nasty)
    h.owner_rows("update tests set title = %s where id = %s", (nasty, tid))
    explain(h, tid, 1, nasty, {"a": nasty})
    page = make(h, monkeypatch, gate_dir, tid)
    html = (gate_dir / f"{tid}.html").read_text(encoding="utf-8")
    assert html.count("</script>") == 2 and "alert(1)<" not in html
    assert "<!--" not in html and "\u2028" not in html
    [q] = page["questions"]
    assert page["title"] == q["prompt"] == q["explanation"] == q["choices"][0]["reason"] == nasty
    assert "default-src 'none'" in html


def test_the_command_prints_only_the_path_and_counts(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    tid = three(h, "gate-6@test.local")
    h.owner_rows("update tests set title = 'TITLE-X' where id = %s", (tid,))
    explain_all(h, tid)
    make(h, monkeypatch, gate_dir, tid)
    out, err = capfd.readouterr()
    file = gate_dir / f"{tid}.html"
    assert out == (
        f"Đã tạo {file}\n3 câu, 3 có Lời giải thích, 0 chưa có, 1 câu có trích dẫn không tìm thấy trong đề\n"
    )
    assert err == ""
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    file.chmod(0o644)
    run(monkeypatch, tid)
    assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_the_file_goes_to_the_folder_that_git_ignores(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # the real folder; nothing is written
    here = Path(__file__).parent
    root = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=here, capture_output=True, text=True, check=True
    ).stdout.strip()
    assert cli.AI_GATE_DIR.relative_to(root).as_posix() == "DEV/exam/ai-gate"
    file = cli.AI_GATE_DIR / f"{uuid4()}.html"
    assert subprocess.run(["git", "check-ignore", "-q", str(file)], cwd=here).returncode == 0


def test_the_command_only_reads(h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tid = three(h, "gate-7@test.local")
    tables = ["tests", "questions", "explain_jobs", "keys.question_explanations", "audit_log"]

    def stored() -> list[Any]:
        return [h.owner_rows(f"select t.xmin::text, t::text as row from {t} t order by 2") for t in tables]

    before = stored()
    make(h, monkeypatch, gate_dir, tid)
    assert stored() == before

    def write(conn: Conn, test_id: Any) -> Any:
        conn.execute("delete from explain_jobs")

    monkeypatch.setattr(cli, "read_test", write)
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        run(monkeypatch, tid)


def test_a_test_that_cannot_be_graded_gives_a_message_and_no_file(
    h: Harness, gate_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h.create_user("gate-8@test.local", "teacher")
    cookie = h.login("gate-8@test.local")
    draft = create(h, cookie)
    section = {"title": "Bài 1", "body": BODY, "questions": QUESTIONS}
    assert h.call(cookie, "PUT", f"/api/tests/{draft}/structure", {"sections": [section]}).status == 200
    empty = three(h, "gate-9@test.local")
    h.owner_rows("delete from questions where test_id = %s", (empty,))

    for args, message in [
        ([], "Cách dùng"),
        (["a", "b"], "Cách dùng"),
        (["../../x"], "Mã Đề không đúng"),
        ([str(uuid4())], "Không có Đề nào"),
        ([draft], "chưa có Phiên bản đã duyệt"),
        ([empty], "không có câu nào"),
    ]:
        with pytest.raises(SystemExit, match=message) as err:
            run(monkeypatch, *args)
        assert isinstance(err.value.code, str)  # printed on stderr, exit code 1
    assert not gate_dir.exists()


def test_a_database_that_does_not_answer(gate_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for url in ("postgres://x:SECRET@127.0.0.1:1/x", "SECRET"):
        monkeypatch.setenv("DATABASE_OWNER_URL", url)
        with pytest.raises(SystemExit, match="Không kết nối được cơ sở dữ liệu") as err:
            run(monkeypatch, str(uuid4()))
        assert "SECRET" not in str(err.value.code)
    assert not gate_dir.exists()


def test_a_folder_that_cannot_be_written(h: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tid = three(h, "gate-13@test.local")
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a folder")
    monkeypatch.setattr(cli, "AI_GATE_DIR", blocked)
    with pytest.raises(SystemExit, match="Không ghi được file") as err:
        run(monkeypatch, tid)
    assert str(blocked) in str(err.value.code)


@pytest.mark.parametrize(
    "older",
    [
        "drop schema public cascade; create schema public",  # nothing was ever migrated
        "alter table keys.question_explanations drop column accepted cascade",  # one migration behind
    ],
)
def test_a_database_that_is_not_migrated(gate_dir: Path, monkeypatch: pytest.MonkeyPatch, older: str) -> None:
    db = create_test_db()
    try:
        teacher = db.insert_user("t@test.local", "teacher")
        with db.owner_pool.connection() as conn:
            row = conn.execute(
                "insert into tests (teacher_id, title, test_type, source_type, duration_minutes)"
                " values (%s, 'T', 'course', 'self_authored', 60) returning id",
                (teacher,),
            ).fetchone()
            assert row is not None
            conn.execute(older.encode())
        monkeypatch.setenv("DATABASE_OWNER_URL", db.url)
        with pytest.raises(SystemExit, match="npa-migrate") as err:
            run(monkeypatch, str(row["id"]))
        assert isinstance(err.value.code, str)  # printed on stderr, exit code 1
    finally:
        db.destroy()
    assert not gate_dir.exists()
