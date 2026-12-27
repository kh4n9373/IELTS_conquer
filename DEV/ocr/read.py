"""Reads one scanned PDF with MinerU on this machine. `npa-worker` runs it in a process of its own.

read.py --check            fails when MinerU or a model file is missing
read.py --owned <folder>   reads source.pdf in the folder and writes result.json there

With --owned the folder belongs to the process that holds the other end of stdin: when that process is gone,
the folder is removed and this process group is killed.
"""

import json
import os
import shutil
import signal
import sys
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any

PAGE_PIXELS = 1754  # the long side of A4 at 150 dpi
SMALLEST_TEXT = 8  # pixels: a thinner picture is a rule or a dot, and the line reader fails on it


def stop_with_the_worker(folder: Path) -> None:
    def wait() -> None:
        os.read(0, 1)  # returns when the worker is gone, even after kill -9
        for _ in range(10):  # MinerU may still be writing into it
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                break
        with suppress(OSError):  # the download folder of the worker, now empty
            folder.parent.rmdir()
        os.killpg(0, signal.SIGKILL)

    threading.Thread(target=wait, daemon=True).start()


def check() -> bool:
    import mineru.parser  # noqa: F401
    from mineru.model.download import verify_model_repo
    from mineru.model.registry import model_repos_for_tier

    return all(verify_model_repo(repo).ready for repo in model_repos_for_tier("standard"))


class Pictures:
    """MinerU cuts a drawing out as a picture without text. Its own line reader finds the numbers in it."""

    def __init__(self, source: Path) -> None:
        import pypdfium2

        self._pdf = pypdfium2.PdfDocument(source)
        self._ocr: Any = None  # loaded only when a page has a picture

    def lines(self, page_idx: int, box: list[float]) -> list[dict[str, Any]]:
        import numpy

        if self._ocr is None:
            from mineru.model.ocr.pytorch_paddle import PytorchPaddleOCR

            self._ocr = PytorchPaddleOCR(det_db_box_thresh=0.3)  # the default misses a lone number
        page = self._pdf[page_idx]
        # Drawn again: the picture MinerU cut out is compressed, and a lone number is lost in it.
        image = page.render(scale=PAGE_PIXELS / max(page.get_size())).to_pil().convert("RGB")
        width, height = image.size
        left, top = int(box[0] * width), int(box[1] * height)
        crop = image.crop((left, top, int(box[2] * width), int(box[3] * height)))
        if min(crop.size) < SMALLEST_TEXT:
            return []
        found = []
        for corners, (text, _score) in self._ocr.ocr(numpy.asarray(crop)[:, :, ::-1].copy())[0] or []:
            xs = [(left + float(x)) / width for x, _ in corners]
            ys = [(top + float(y)) / height for _, y in corners]
            found.append({"text": text, "bbox": [min(xs), min(ys), max(xs), max(ys)]})
        return found


def finish_blocks(blocks: list[Any], page_idx: int, pictures: Pictures) -> None:
    """Adds `lines` to every picture."""
    for block in blocks:
        if block["type"] in ("image_body", "chart_body"):
            block["lines"] = pictures.lines(page_idx, block["bbox"])
        elif isinstance(block.get("content"), list):
            finish_blocks(block["content"], page_idx, pictures)


def read(folder: Path) -> None:
    from mineru.parser import parse
    from mineru.parser.pagination import disable_pdf_pagination

    with disable_pdf_pagination():  # a long page stays one page, as the app counted it
        result = parse(folder / "source.pdf", tier="standard", ocr_mode="ocr", image_analysis=False)
    pages = result.to_dict()["pages"]
    pictures = Pictures(folder / "source.pdf")
    for page in pages:
        finish_blocks(page.setdefault("blocks", []), page["page_idx"], pictures)
    (folder / "result.json").write_text(json.dumps({"pages": pages}), encoding="utf-8")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["--check"]:
            sys.exit(0 if check() else 1)
        case ["--owned", name]:
            stop_with_the_worker(Path(name))
            read(Path(name))
        case _:
            sys.exit(__doc__)
