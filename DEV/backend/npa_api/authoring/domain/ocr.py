"""Scanning the files of a test (OCR): what a finished scan is and what may be done with it.
Pure: no database, no HTTP. Errors carry a fixed code and never any provider text."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from .asset import AssetKind
from .key_import import KeyLine
from .regions import BBox
from .test import Status

ErrorCode = Literal[
    "auth_failed",
    "quota_exceeded",
    "provider_error",
    "provider_timeout",
    "bad_result",
    "storage_error",
    "lease_expired",
    "parse_failed",
    "scan_too_long",
]
Rows = list[tuple[int, str]]  # page number and its text


class OcrError(Exception):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code: ErrorCode = code


@dataclass(frozen=True)
class OcrLine:
    text: str
    bbox: BBox | None
    confidence: float | None


@dataclass(frozen=True)
class OcrPage:
    page: int
    text: str
    lines: list[OcrLine]


def storable_text(text: str) -> str:
    text = text.replace("\x00", "")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise OcrError("bad_result") from None
    return text


def clean_pages(pages: Sequence[OcrPage], page_count: int) -> Rows:
    # A partial result must not look like a finished scan.
    if len(pages) != page_count:
        raise OcrError("bad_result")
    seen: set[int] = set()
    out: Rows = []
    for page in pages:
        if page.page < 1 or page.page > page_count or page.page in seen:
            raise OcrError("bad_result")
        seen.add(page.page)
        out.append((page.page, storable_text(page.text)))
    return out


def key_lines(pages: Sequence[OcrPage]) -> list[KeyLine]:
    return [
        KeyLine(storable_text(line.text), page.page, line.bbox, line.confidence, scanned=True)
        for page in sorted(pages, key=lambda p: p.page)
        for line in page.lines
    ]


def text_layer_rows(lines: Sequence[KeyLine], page_count: int) -> Rows:
    """The text of a PDF that needs no OCR. A page without text is an empty row."""
    pages: dict[int, list[str]] = {}
    for line in lines:
        pages.setdefault(line.page or 0, []).append(line.text.replace("\x00", ""))
    return [(n, "\n".join(pages.get(n, []))) for n in range(1, page_count + 1)]


def is_locked(kind: AssetKind, status: Status) -> bool:
    """A key is read into a draft only. The page text of a student file is of use after publishing too."""
    return status == "archived" or (kind == "key_source" and status != "draft")


def takes_questions(status: Status, has_questions: bool) -> bool:
    """Parsed questions only fill an empty draft: they never replace what the teacher wrote."""
    return status == "draft" and not has_questions


def found_answers(counts: Mapping[str, int]) -> bool:
    """`counts` as `apply_drafts` gives them. Another paid scan of a file without any would read the same."""
    return bool(counts["filled"] or counts["flagged"] or counts["kept"])
