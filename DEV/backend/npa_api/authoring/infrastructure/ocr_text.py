"""What the OCR readers share: their text blocks become lines, their boxes become page fractions."""

import re
from html.parser import HTMLParser
from typing import cast

from ..domain.regions import BBox, fraction_box

TABLE = re.compile(r"<table\b.*?(?:</table\s*>|\Z)", re.IGNORECASE | re.DOTALL)
NEWLINE = re.compile(r"\r\n|\r|\n")


def is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def parse_bbox(value: object, width: object, height: object) -> BBox | None:
    """Provider pixels become page fractions. Anything unusable means no box, never a wrong one."""
    if not isinstance(value, list) or len(value) != 4:
        return None
    if not all(is_number(n) for n in (*value, width, height)):
        return None
    try:
        x0, y0, x1, y1 = (float(n) for n in value)
        return fraction_box(x0, y0, x1, y1, float(cast(float, width)), float(cast(float, height)))
    except OverflowError:  # JSON integers have no size limit
        return None


class TableText(HTMLParser):
    """Collects the text of table cells, row by row. Nothing is rendered and no markup is kept."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[str] = []
        self._row: list[str] = []
        self._cell: list[str] | None = None
        self._hidden = 0

    def _end_cell(self) -> None:
        if self._cell is not None:
            text = " ".join("".join(self._cell).split())
            if text:
                self._row.append(text)
        self._cell = None

    def end_row(self) -> None:
        self._end_cell()
        if self._row:
            self.rows.append(" ".join(self._row))
        self._row = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._hidden += 1
        elif tag == "tr":
            self.end_row()
        elif tag in ("td", "th"):
            self._end_cell()
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in ("td", "th"):
            self._end_cell()
        elif tag in ("tr", "table"):
            self.end_row()

    def handle_data(self, data: str) -> None:
        if self._cell is not None and not self._hidden:
            self._cell.append(data)


def table_rows(markup: str) -> list[str]:
    parser = TableText()
    parser.feed(markup)
    parser.close()
    parser.end_row()
    return parser.rows


def plain_lines(text: str) -> list[str]:
    return [row.strip() for row in NEWLINE.split(text) if row.strip()]


def block_lines(content: str) -> list[str]:
    """One text line per printed line or table row, in reading order."""
    out: list[str] = []
    position = 0
    for found in TABLE.finditer(content):
        out += plain_lines(content[position : found.start()])
        out += table_rows(found.group())
        position = found.end()
    return out + plain_lines(content[position:])
