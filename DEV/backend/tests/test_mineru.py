"""Scans read by MinerU on this machine. A fake process stands in for it, except in the last test."""

import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes import make_pdf
from PIL import Image, ImageDraw, ImageFont

from npa_api import worker
from npa_api.authoring.application.ocr_jobs import LEASE, LEASE_MARGIN
from npa_api.authoring.application.ocr_ports import OcrJobExpired
from npa_api.authoring.domain.key_import import parse_key_lines
from npa_api.authoring.domain.ocr import OcrError, OcrPage, key_lines
from npa_api.authoring.infrastructure import mineru
from npa_api.authoring.infrastructure.gemini import INSTRUCTIONS, TIMEOUT_SECONDS, GeminiParser
from npa_api.authoring.infrastructure.mineru import PICTURE_END, PICTURE_START, MineruOcrProvider

FAKE = Path(__file__).parent / "fake_ocr.py"
# MinerU's reading of an invented exam: a table, a drawing with numbers and a line of answers.
FIXTURE = Path(__file__).parent / "fixtures" / "mineru_result.json"
Json = dict[str, Any]


def provider(tmp_path: Path, what: str, file: Path | None = None, limit: float = 20) -> MineruOcrProvider:
    command = [sys.executable, str(FAKE), what, str(file or tmp_path / "file")]
    return MineruOcrProvider(command, tmp_path / "home", limit)


def pdf(tmp_path: Path, content: bytes | None = None) -> Path:
    """As the worker leaves it: alone in a folder of its own."""
    folder = tmp_path / "download"
    folder.mkdir(exist_ok=True)
    path = folder / "source.pdf"
    path.write_bytes(content or make_pdf())
    return path


def read(tmp_path: Path, result: Json | bytes) -> list[OcrPage]:
    file = tmp_path / "found.json"
    file.write_bytes(result if isinstance(result, bytes) else json.dumps(result).encode())
    ocr = provider(tmp_path, "result", file)
    return ocr.pages(ocr.status(ocr.submit(pdf(tmp_path))))


def spans(*texts: str) -> list[Json]:
    return [{"type": "text", "content": text} for text in texts]


def block(content: Any, kind: str = "text", bbox: Any = (0.1, 0.2, 0.3, 0.4), **more: Any) -> Json:
    return {"type": kind, "index": 0, "bbox": bbox, "content": content, **more}


def page(*blocks: Any, idx: Any = 0) -> Json:
    return {"page_idx": idx, "blocks": list(blocks)}


def picture(*lines: Json) -> Json:
    return block(
        [block(spans("Figure 1"), "image_caption"), block("", "image_body", lines=list(lines))], "image"
    )


# ---- what a reading becomes ----


def test_a_real_reading_keeps_order_tables_and_the_numbers_in_the_drawing(tmp_path: Path) -> None:
    first, second = read(tmp_path, FIXTURE.read_bytes())
    assert (first.page, second.page) == (1, 2)
    rows = first.text.split("\n")
    assert rows[:3] == [
        "Questions 15–19",
        "Complete each sentence with the correct ending, A-G, below.",
        "15 The early glass lamps",
    ]
    assert rows[rows.index("19 Modern collectors") + 2] == "B were paid 12 shillings and 6 pence a week."
    drawing = second.text.split("[Picture]\n")[1].split("\n[End of picture]")[0]
    assert all(number in drawing for number in ("24", "25", "27", "glass body"))
    assert second.text.index("Label the diagram") < second.text.index("[Picture]")
    assert second.text.index("[End of picture]") < second.text.index("Questions 28–30")
    assert all(line.bbox and line.confidence is None for p in (first, second) for line in p.lines)
    drafts = {d.number: d for d in parse_key_lines(key_lines([second]))}
    assert (drafts[20].answers, drafts[24].flagged, drafts[28].answers) == (["NOT GIVEN"], True, ["mould"])


def test_nested_blocks_keep_their_own_boxes(tmp_path: Path) -> None:
    link = {"type": "hyperlink", "url": "https://x.test", "content": spans("linked")}
    items = block(
        [block(spans("1 A"), bbox=[0, 0, 0.5, 0.1]), block(spans("2 B"), bbox=[0, 0.1, 1, 1])], "list"
    )
    [found] = read(tmp_path, {"pages": [page(block([*spans("see "), link]), items)]})
    assert found.text == "see linked\n1 A\n2 B"
    assert [line.bbox for line in found.lines] == [(0.1, 0.2, 0.3, 0.4), (0, 0, 0.5, 0.1), (0, 0.1, 1, 1)]


def test_a_table_is_one_line_a_row(tmp_path: Path) -> None:
    markup = "<table><tr><td>1</td><td>TRUE</td></tr><tr><td>2 &amp; 3</td></tr></table>"
    table = block([block(spans("Key"), "table_caption"), block(markup, "table_body")], "table")
    [found] = read(tmp_path, {"pages": [page(table)]})
    assert [line.text for line in found.lines] == ["Key", "1 TRUE", "2 & 3"]
    assert found.text == "Key\n1 TRUE\n2 & 3"


def test_page_headers_and_numbers_are_kept(tmp_path: Path) -> None:
    [found] = read(
        tmp_path, {"pages": [page(block(spans("12"), "page_number"), block(spans("H"), "header"))]}
    )
    assert found.text == "12\nH"


def test_text_in_a_picture_is_marked_in_the_page_but_never_a_line(tmp_path: Path) -> None:
    drawing = picture({"text": "24 rim", "bbox": [0.1, 0.1, 0.2, 0.2]}, {"text": " ", "bbox": None})
    [found] = read(tmp_path, {"pages": [page(block(spans("before")), drawing, block(spans("after")))]})
    assert found.text == "before\nFigure 1\n[Picture]\n24 rim\n[End of picture]\nafter"
    assert [line.text for line in found.lines] == ["before", "Figure 1", "24 rim", "after"]
    [draft] = parse_key_lines(key_lines([found]))
    assert (draft.number, draft.answers, draft.flagged) == (24, ["rim"], True)


def test_a_picture_without_text_adds_nothing(tmp_path: Path) -> None:
    photo = block([block("a guess at what it shows", "image_body", lines=[])], "image")
    pages = read(tmp_path, {"pages": [page(photo), page(idx=1)]})
    assert [(p.page, p.text, p.lines) for p in pages] == [(1, "", []), (2, "", [])]


@pytest.mark.parametrize(
    "bbox",
    [
        None,
        [],
        [0, 0, 1],
        [0, 0, 1.1, 1],
        [-0.1, 0, 1, 1],
        [0.5, 0, 0.5, 1],
        [0, "0", 1, 1],
        [0, 0, True, 1],
        "x",
    ],
)
def test_an_unusable_box_is_dropped_and_the_text_stays(tmp_path: Path, bbox: Any) -> None:
    drawing = picture({"text": "24", "bbox": bbox})
    [found] = read(tmp_path, {"pages": [page(block(spans("1 A"), bbox=bbox), drawing)]})
    assert [(line.text, line.bbox) for line in found.lines if line.text != "Figure 1"] == [
        ("1 A", None),
        ("24", None),
    ]


@pytest.mark.parametrize(
    "result",
    [
        b"",
        b"not json",
        b"\xff\xfe",
        b"[]",
        b"{}",
        b'{"pages": 3}',
        b"[" * 200_000,
        {"pages": ["x"]},
        {"pages": [{"page_idx": 0}]},
        {"pages": [page(idx="0")]},
        {"pages": [page(idx=True)]},
        {"pages": [page("x")]},
        {"pages": [page({"type": "text"})]},
        {"pages": [page(block(None))]},
        {"pages": [page(block(5))]},
        {"pages": [page(block(["x"]))]},
        {"pages": [page(block([{"type": "text", "content": 5}]))]},
        {"pages": [page(block([5], "list"))]},
        {"pages": [page(block("<table>", "list"))]},
        {"pages": [page(block("", "image_body"))]},
        {"pages": [page(block("", "image_body", lines=[{"text": 5, "bbox": None}]))]},
    ],
)
def test_a_malformed_result_is_refused(tmp_path: Path, result: Json | bytes) -> None:
    with pytest.raises(OcrError) as caught:
        read(tmp_path, result)
    assert caught.value.code == "bad_result"
    assert caught.value.__suppress_context__


def test_an_oversized_result_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = {"pages": [page(block(spans("x" * 100)))]}
    size = len(json.dumps(result))
    monkeypatch.setattr(mineru, "MAX_RESULT_BYTES", size)
    assert len(read(tmp_path, result)) == 1
    monkeypatch.setattr(mineru, "MAX_RESULT_BYTES", size - 1)
    with pytest.raises(OcrError) as caught:
        read(tmp_path, result)
    assert caught.value.code == "bad_result"


# ---- what the question parser is told ----


def request_for(*texts: str) -> bytes:
    sent: list[bytes] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.read())
        return httpx.Response(500)

    parser = GeminiParser("key", httpx.Client(transport=httpx.MockTransport(answer)))
    with pytest.raises(OcrError):
        parser(list(enumerate(texts, 1)))
    return sent[0]


@pytest.mark.parametrize(
    ("text", "digest"),
    [
        ("1 What is it?", "8ffb5c17aac8ed56351a9a265f2b3fce291736e043809f81742430eb4e0fbb64"),
        ("see [Picture] here", "53197046e8937e074af1df2c2ae8f98e8eef335ae224c38daba1957fd0e5efcb"),
    ],
)
def test_without_a_drawing_the_request_is_the_one_before_mineru(text: str, digest: str) -> None:
    """The digests come from the code before #239. Replace them only when the prompt is changed on purpose."""
    assert hashlib.sha256(request_for(text, "two")).hexdigest() == digest


@pytest.mark.parametrize(
    "text",
    ["[Picture]", "[End of picture]\n1 A", "[Picture] 1\n[End of picture]", "[End of picture]\n[Picture]"],
)
def test_an_exam_that_prints_a_mark_gets_no_extra_instruction(text: str) -> None:
    system = json.loads(request_for(text, "two"))["systemInstruction"]["parts"][0]["text"]
    assert system == INSTRUCTIONS


def test_with_a_drawing_the_parser_is_told_what_the_marks_mean() -> None:
    sent = json.loads(request_for("one", f"1 A\n{PICTURE_START}\n24 rim\n{PICTURE_END}\n2 B"))
    system = sent["systemInstruction"]["parts"][0]["text"]
    assert system.startswith(INSTRUCTIONS)
    extra = " ".join(system.removeprefix(INSTRUCTIONS).split())
    assert f"between {PICTURE_START} and {PICTURE_END}" in extra
    assert "one entry for each question number in it, with an empty prompt" in extra
    assert "Return each number once" in extra
    assert "also printed outside the drawing, take it from there" in extra


# ---- the limits ----


def test_a_reading_and_the_questions_fit_in_the_time_a_worker_holds_a_job() -> None:
    limit = worker.mineru_provider()._limit
    assert timedelta(seconds=limit + TIMEOUT_SECONDS) + LEASE_MARGIN <= LEASE


def test_the_longest_file_fits_in_the_time_limit() -> None:
    measured = 18.5  # seconds a page with the start of MinerU, on a busy M1 Pro (docs/adr/0004)
    assert mineru.MAX_SCAN_PAGES * measured <= mineru.LIMIT_SECONDS


def test_a_file_with_too_many_pages_is_refused_before_it_is_read(tmp_path: Path) -> None:
    ocr = reader(tmp_path)
    with pytest.raises(OcrError) as caught:
        ocr.submit(pdf(tmp_path, make_pdf(mineru.MAX_SCAN_PAGES + 1, None)))
    assert caught.value.code == "scan_too_long"
    assert not (tmp_path / "runs").exists()
    ocr.submit(pdf(tmp_path, make_pdf(mineru.MAX_SCAN_PAGES, None)))
    assert runs(tmp_path) == 1


def test_a_file_that_is_no_pdf_is_a_bad_result(tmp_path: Path) -> None:
    with pytest.raises(OcrError) as caught:
        reader(tmp_path).submit(pdf(tmp_path, b"%PDF-1.4 broken"))
    assert caught.value.code == "bad_result"
    assert not (tmp_path / "runs").exists()


# ---- the process ----


def test_the_process_sees_only_its_own_settings_and_an_opaque_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "the-key")
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")
    monkeypatch.setenv("MINERU_API_KEY", "remote")
    provider(tmp_path, "look", tmp_path / "seen").submit(pdf(tmp_path))
    seen = json.loads((tmp_path / "seen").read_text())
    folder = seen["folder"]
    given = {name: value for name, value in seen["env"].items() if name not in ADDED_BY_THE_SYSTEM}
    assert given == {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": folder,
        "TMPDIR": folder,
        "MINERU_HOME": str(tmp_path / "home"),
        "MINERU_MODEL_SOURCE": "local",
        "MINERU_TELEMETRY_DISABLED": "1",
        "HF_HUB_OFFLINE": "1",
    }
    assert seen["session"] != os.getsid(0)  # so Ctrl+C does not reach it
    assert not Path(folder).exists()


# macOS and Python add these to an empty environment.
ADDED_BY_THE_SYSTEM = {"__CF_USER_TEXT_ENCODING", "LC_CTYPE", "__PYVENV_LAUNCHER__"}


def ended(pid: int) -> bool:
    for _ in range(100):
        state = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
        if state.stdout.strip()[:1] in ("", "Z"):
            return True
        time.sleep(0.05)
    return False


def wait_for(file: Path) -> tuple[int, int, Path]:
    for _ in range(400):
        if file.exists():
            pid, child, folder = file.read_text().split(" ", 2)
            return int(pid), int(child), Path(folder)
        time.sleep(0.05)
    raise AssertionError("the process did not start")


@pytest.mark.parametrize(
    ("what", "code"), [("broken", "provider_error"), ("killed", "provider_error"), ("nothing", "bad_result")]
)
def test_a_failed_reading_is_a_fixed_code_and_leaves_nothing(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], what: str, code: str
) -> None:
    path = pdf(tmp_path)
    with pytest.raises(OcrError) as caught:
        provider(tmp_path, what).submit(path)
    assert caught.value.code == code
    shown = "".join(traceback.format_exception(caught.value))
    assert "invented-text" not in shown and str(tmp_path) not in shown
    assert list(path.parent.iterdir()) == []
    assert capfd.readouterr() == ("", "")


def test_a_program_that_cannot_start_is_a_provider_error(tmp_path: Path) -> None:
    path = pdf(tmp_path)
    ocr = MineruOcrProvider([str(tmp_path / "missing")], tmp_path)
    with pytest.raises(OcrError) as caught:
        ocr.submit(path)
    assert caught.value.code == "provider_error"
    assert list(path.parent.iterdir()) == []
    assert ocr.check() is False


def test_a_reading_over_the_limit_is_killed_with_its_children(tmp_path: Path) -> None:
    path = pdf(tmp_path)
    with pytest.raises(OcrError) as caught:
        provider(tmp_path, "slow", tmp_path / "pids", limit=3).submit(path)
    assert caught.value.code == "provider_timeout"
    pid, child, folder = wait_for(tmp_path / "pids")
    assert ended(pid) and ended(child)
    assert not folder.exists()


def test_an_interrupted_worker_kills_the_reading(tmp_path: Path) -> None:
    """Whatever ends `submit`, nothing keeps running."""

    def interrupt(_signal: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGUSR1, interrupt)
    pids = tmp_path / "pids"

    def when_started() -> None:
        wait_for(pids)
        os.kill(os.getpid(), signal.SIGUSR1)

    thread = threading.Thread(target=when_started)
    thread.start()
    try:
        with pytest.raises(KeyboardInterrupt):
            provider(tmp_path, "slow", pids).submit(pdf(tmp_path))
    finally:
        thread.join()
        signal.signal(signal.SIGUSR1, previous)
    pid, child, folder = wait_for(pids)
    assert ended(pid) and ended(child)
    assert not folder.exists()


def test_a_killed_worker_leaves_no_process_and_no_file(tmp_path: Path) -> None:
    pids, path = tmp_path / "pids", pdf(tmp_path)
    code = (
        "import sys; from pathlib import Path;"
        "from npa_api.authoring.infrastructure.mineru import MineruOcrProvider as M;"
        "M(sys.argv[3:], Path(sys.argv[2])).submit(Path(sys.argv[1]))"
    )
    fake = [sys.executable, str(FAKE), "slow", str(pids)]
    process = subprocess.Popen([sys.executable, "-c", code, str(path), str(tmp_path), *fake])
    try:
        pid, child, folder = wait_for(pids)
        assert (folder / "source.pdf").exists()
    finally:
        process.kill()
        process.wait()
    assert ended(pid) and ended(child)
    assert not folder.exists()
    assert not path.parent.exists()  # the downloaded exam is gone too


# ---- one reading for each job ----


def runs(tmp_path: Path) -> int:
    return len((tmp_path / "runs").read_text().split())


def reader(tmp_path: Path) -> MineruOcrProvider:
    (tmp_path / "found.json").write_text(json.dumps({"pages": [page(block(spans("1 A")))]}))
    return provider(tmp_path, "result", tmp_path / "found.json")


@pytest.mark.parametrize("job_id", ["paddle-job-1", ""])
def test_a_job_id_from_elsewhere_has_expired(tmp_path: Path, job_id: str) -> None:
    ocr = reader(tmp_path)
    with pytest.raises(OcrJobExpired):
        ocr.status(job_id)
    ocr.submit(pdf(tmp_path))
    with pytest.raises(OcrJobExpired):
        ocr.status(job_id)


def test_only_the_last_reading_is_kept(tmp_path: Path) -> None:
    ocr = reader(tmp_path)
    first = ocr.submit(pdf(tmp_path))
    second = ocr.submit(pdf(tmp_path, make_pdf(2)))
    assert ocr.status(second).state == "done"
    with pytest.raises(OcrJobExpired):
        ocr.status(first)


def test_a_reading_whose_id_was_never_saved_is_not_done_again(tmp_path: Path) -> None:
    ocr = reader(tmp_path)
    first = ocr.submit(pdf(tmp_path))
    assert ocr.submit(pdf(tmp_path)) == first
    assert runs(tmp_path) == 1
    ocr.pages(ocr.status(first))
    assert ocr.submit(pdf(tmp_path)) != first  # its pages were taken and refused: read again
    assert runs(tmp_path) == 2


# ---- the real program ----


# Five rows: MinerU does not take a frame of two rows for a table, and loses the letters.
ENDINGS = [
    "burned for no more than 4 hours.",
    "were paid 12 shillings a week.",
    "was refused because of a spelling error.",
    "cracked when the weather was cold.",
    "were sold to more than 30 countries.",
]


def scan(tmp_path: Path) -> Path:
    """Two pages of pictures: questions 1 to 8 with a table, then a drawing with 9 to 11 and answers."""
    font = ImageFont.load_default(34)
    pages = [Image.new("RGB", (1654, 2339), "white") for _ in range(2)]
    first, second = (ImageDraw.Draw(image) for image in pages)
    first.text((150, 150), "Questions 1-8", font=ImageFont.load_default(44), fill="black")
    asked = ["Lamps", "Workers", "Whale oil", "The patent", "Collectors", "Copper", "The owner", "Fires"]
    for n, words in enumerate(asked, 1):
        first.text((150, 200 + 70 * n), f"{n} {words} in the early glass trade", font=font, fill="black")
    for n, words in enumerate(ENDINGS):
        top = 950 + 80 * n
        first.rectangle((150, top, 250, top + 80), outline="black", width=3)
        first.rectangle((250, top, 1300, top + 80), outline="black", width=3)
        first.text((185, top + 20), "ABCDE"[n], font=font, fill="black")
        first.text((280, top + 20), words, font=font, fill="black")
    second.text((150, 150), "Label the diagram below.", font=font, fill="black")
    second.polygon(
        [(600, 400), (900, 400), (1000, 600), (1000, 900), (500, 900), (500, 600)], "#ddd", "black", 4
    )
    second.text((660, 640), "glass body", font=font, fill="black")
    for n, (line, place) in enumerate(
        [
            ((900, 450, 1150, 450), (1170, 430)),
            ((1000, 750, 1150, 750), (1170, 730)),
            ((750, 900, 750, 1000), (700, 1010)),
        ],
        9,
    ):
        second.line(line, "black", 3)
        second.text(place, f"{n} ............", font=font, fill="black")
    second.text((150, 1300), "Answers", font=ImageFont.load_default(44), fill="black")
    for n, answer in enumerate(["TRUE", "viii", "side handle"], 1):
        second.text((150, 1330 + 70 * n), f"{n} {answer}", font=font, fill="black")
    path = tmp_path / "download" / "source.pdf"
    path.parent.mkdir()
    pages[0].save(path, "PDF", save_all=True, append_images=pages[1:], resolution=200)
    return path


@pytest.mark.mineru
def test_the_real_mineru_reads_a_scan_without_a_network(tmp_path: Path) -> None:
    """The system refuses this process and its children any network."""
    real = worker.mineru_provider()
    no_network = ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)"]
    ocr = MineruOcrProvider([*no_network, *real._command], real._home)
    if not real.check():
        pytest.fail("MinerU is not installed: see 'Read scans on this machine' in DEV/README.md")
    path = scan(tmp_path)
    first, second = ocr.pages(ocr.status(ocr.submit(path)))
    for number in range(1, 9):
        assert any(line.text.startswith(f"{number} ") for line in first.lines), number
    for letter, words in zip("ABCDE", ENDINGS, strict=True):
        assert f"{letter} {words}" in first.text.split("\n")
    drawing = second.text.split("[Picture]")[1].split("[End of picture]")[0]
    assert all(number in drawing for number in ("9", "10", "11")), drawing
    drafts = {d.number: (d.answers, d.flagged) for d in parse_key_lines(key_lines([second]))}
    assert drafts[1] == (["TRUE"], True) and drafts[2] == (["viii"], True)
    assert list(path.parent.iterdir()) == []
