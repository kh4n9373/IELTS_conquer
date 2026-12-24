"""Several threads read PDFs at once. PDFium crashes the whole process when two threads are inside it."""

import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fakes import make_pdf

from npa_api.authoring.application.ports import PdfRejected
from npa_api.authoring.infrastructure.pdf import inspect_pdf
from npa_api.authoring.infrastructure.pdf_lines import pdf_lines

THREADS = 6
ROUNDS = 15
PAGES = 20


def test_threads_reading_pdfs_at_once_get_the_right_results(tmp_path: Path) -> None:
    (tmp_path / "good.pdf").write_bytes(make_pdf(PAGES, "1. TRUE"))
    (tmp_path / "locked.pdf").write_bytes(make_pdf(encrypted=True))
    # In a child process, so a crash fails this test and not the whole test run.
    child = subprocess.run(
        [sys.executable, __file__, str(tmp_path)], capture_output=True, text=True, timeout=60
    )
    assert child.returncode == 0, child.stderr


def read_all(folder: Path, start: threading.Barrier) -> None:
    start.wait()
    for _ in range(ROUNDS):
        info = inspect_pdf(folder / "good.pdf")
        assert (info.page_count, info.has_text_layer) == (PAGES, True)
        lines = pdf_lines(folder / "good.pdf")
        assert [(line.page, line.text) for line in lines] == [(n + 1, "1. TRUE") for n in range(PAGES)]
        assert all(line.bbox is not None for line in lines)
        for read in (inspect_pdf, pdf_lines):
            try:
                read(folder / "locked.pdf")
            except PdfRejected:
                continue
            raise AssertionError("a file with a password was read")


if __name__ == "__main__":
    start = threading.Barrier(THREADS)
    with ThreadPoolExecutor(THREADS) as pool:
        for done in [pool.submit(read_all, Path(sys.argv[1]), start) for _ in range(THREADS)]:
            done.result()
