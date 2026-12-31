"""Reads the lines of a key file (Bảng đáp án), a PDF or a Word file."""

from pathlib import Path

from ..domain.key_import import KeyLine
from .docx import docx_lines
from .pdf import MAGIC
from .pdf_lines import pdf_lines


def key_lines(path: Path) -> list[KeyLine]:
    with path.open("rb") as f:
        is_pdf = f.read(len(MAGIC)) == MAGIC
    return pdf_lines(path) if is_pdf else docx_lines(path)
