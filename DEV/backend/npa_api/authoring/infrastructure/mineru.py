"""Reads scans with MinerU on this machine: `DEV/ocr/read.py`, one process for each file (docs/adr/0004).

The process gets none of the worker's settings and its output is not shown. Its result is untrusted."""

import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

from ..domain.ocr import OcrError, OcrLine, OcrPage, clean_pages
from .ocr_text import block_lines, parse_bbox, plain_lines
from .pdf import PDFIUM_LOCK

# With the 4 minutes Gemini may take, a file still fits in the 15 minutes a worker holds a job.
LIMIT_SECONDS = 600
MAX_SCAN_PAGES = 30  # about 18 seconds each. The web texts `pdfFlow.tooLong` name this number.
CHECK_SECONDS = 120
MAX_RESULT_BYTES = 20 * 1024 * 1024
CONTAINERS = frozenset({"list", "index", "image", "table", "chart", "code"})
PICTURES = frozenset({"image_body", "chart_body"})
# In the page text only, never a line: the question parser is told what they mean.
PICTURE_START, PICTURE_END = "[Picture]", "[End of picture]"


def span_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "".join(span_text(span["content"]) for span in content)


def read_block(block: Any, texts: list[str], lines: list[OcrLine]) -> None:
    kind, content = block["type"], block["content"]
    if kind in CONTAINERS:
        for child in content:
            read_block(child, texts, lines)
        return
    if kind not in PICTURES:
        box = parse_bbox(block.get("bbox"))
        found = [OcrLine(text, box, None) for text in block_lines(span_text(content))]
        texts += [line.text for line in found]
    else:  # its `content` is a guess at what the picture shows
        found = [
            OcrLine(text, parse_bbox(line["bbox"]), None)
            for line in block["lines"]
            for text in plain_lines(line["text"])
        ]
        if found:
            texts += [PICTURE_START, *(line.text for line in found), PICTURE_END]
    lines += found


def read_page(raw: Any) -> OcrPage:
    if type(raw["page_idx"]) is not int:
        raise TypeError
    texts: list[str] = []
    lines: list[OcrLine] = []
    for block in raw["blocks"]:
        read_block(block, texts, lines)
    return OcrPage(page=raw["page_idx"] + 1, text="\n".join(texts), lines=lines)


def read_result(path: Path) -> list[OcrPage]:
    try:
        with path.open("rb") as handle:
            body = handle.read(MAX_RESULT_BYTES + 1)
        if len(body) > MAX_RESULT_BYTES:
            raise ValueError
        return [read_page(raw) for raw in json.loads(body)["pages"]]
    except (OSError, AttributeError, KeyError, TypeError, ValueError, RecursionError):
        # `from None` keeps exam text, which these can quote, out of any traceback.
        raise OcrError("bad_result") from None


def page_count(path: Path) -> int:
    try:
        with PDFIUM_LOCK, pdfium.PdfDocument(str(path)) as document:
            return len(document)
    except pdfium.PdfiumError:
        raise OcrError("bad_result") from None


class MineruOcrProvider:
    """Keeps the pages of the last file in memory: a worker that could not save them reads them from here."""

    def __init__(self, command: list[str], home: Path, limit: float = LIMIT_SECONDS) -> None:
        self._command = command
        self._home = home
        self._limit = limit
        self._digest = ""  # of the last file
        self._pages: list[OcrPage] = []

    def _env(self, folder: str) -> dict[str, str]:
        return {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": folder,
            "TMPDIR": folder,
            # Its own, so a personal MinerU setting cannot name a remote server.
            "MINERU_HOME": str(self._home),
            "MINERU_MODEL_SOURCE": "local",
            "MINERU_TELEMETRY_DISABLED": "1",
            "HF_HUB_OFFLINE": "1",
        }

    def check(self) -> bool:
        """Whether the program and its models are there. Downloads nothing."""
        with tempfile.TemporaryDirectory() as folder:
            try:
                done = subprocess.run(  # noqa: S603 - a fixed command, no shell
                    [*self._command, "--check"],
                    env=self._env(folder),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=CHECK_SECONDS,
                )
            except (OSError, subprocess.TimeoutExpired):
                return False
        return done.returncode == 0

    def read(self, path: Path) -> list[OcrPage]:
        """Moves the file at `path` away: if the worker is killed, the process removes the only copy."""
        count = page_count(path)
        if count > MAX_SCAN_PAGES:
            raise OcrError("scan_too_long")
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if digest == self._digest:
            return self._pages
        folder = Path(tempfile.mkdtemp(dir=path.parent))
        try:
            path.replace(folder / "source.pdf")
            self._run(folder)
            pages = read_result(folder / "result.json")
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        with suppress(OcrError):  # pages the job will refuse are not kept: the next try reads again
            clean_pages(pages, count)
            self._digest, self._pages = digest, pages
        return pages

    def _run(self, folder: Path) -> None:
        try:
            process = subprocess.Popen(  # noqa: S603 - a fixed command, no shell
                [*self._command, "--owned", str(folder)],
                env=self._env(str(folder)),
                stdin=subprocess.PIPE,  # closes when the worker is gone, which stops the process
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,  # Ctrl+C does not reach it, and it can be killed with its children
            )
        except OSError:
            raise OcrError("provider_error") from None
        try:
            code = process.wait(self._limit)
        except subprocess.TimeoutExpired:
            raise OcrError("provider_timeout") from None
        finally:
            # macOS answers PermissionError when only ended processes are left in the group.
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            if process.stdin:
                process.stdin.close()
        if code != 0:
            raise OcrError("provider_error")
