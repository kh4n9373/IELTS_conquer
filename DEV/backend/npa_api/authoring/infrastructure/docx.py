"""Reads the text of a Word file (.docx) with the standard library.

The file is untrusted. Only two parts of the zip are opened, each up to a limit, and any DTD is refused, so no
entity is ever expanded or fetched. The XML is read as a stream: no tree of it is kept."""

import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from xml.parsers import expat

from ..application.ports import PdfInfo, PdfRejected
from ..domain.key_import import BARE, KeyLine, counts_up, tidy
from .pdf import file_digest

MAX_FILE = 10 * 1024 * 1024
MAX_XML = 5 * 1024 * 1024  # of one part, unpacked
MAX_DEPTH = 200
CHUNK = 64 * 1024

WORD = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
}
MAIN_PART = re.compile(r"word/document[0-9]*\.xml")
# Old text of a tracked change, positions of tab stops, and the second copy of a text box.
SKIPPED = {"moveFrom", "pPrChange", "tabs", "Fallback"}

Attributes = dict[str, str]


def value(attributes: Attributes, name: str = "val") -> str:
    return next((v for k, v in attributes.items() if k.rpartition(" ")[2] == name), "")


def read_part(
    archive: zipfile.ZipFile,
    name: str,
    start: Callable[[str, Attributes], None],
    end: Callable[[str], None] = lambda name: None,
    text: Callable[[str], None] = lambda data: None,
) -> None:
    """Calls back with the names of the Word elements, without their namespace."""
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    depth = skipped = 0

    def refuse(*_: object) -> None:
        raise PdfRejected("corrupt_docx")

    def on_start(full: str, attributes: Attributes) -> None:
        nonlocal depth, skipped
        depth += 1
        if depth > MAX_DEPTH:
            refuse()
        space, _, local = full.rpartition(" ")
        if skipped or local in SKIPPED:
            skipped += 1
        elif space in WORD:
            start(local, attributes)

    def on_end(full: str) -> None:
        nonlocal depth, skipped
        depth -= 1
        space, _, local = full.rpartition(" ")
        if skipped:
            skipped -= 1
        elif space in WORD:
            end(local)

    parser.StartDoctypeDeclHandler = refuse
    parser.StartElementHandler = on_start
    parser.EndElementHandler = on_end
    parser.CharacterDataHandler = lambda data: None if skipped else text(data)
    info = archive.getinfo(name)
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        refuse()  # the others may ask for gigabytes of memory
    size = 0
    with archive.open(info) as part:
        while chunk := part.read(CHUNK):
            size += len(chunk)
            if size > MAX_XML:
                raise PdfRejected("docx_too_large")
            parser.Parse(chunk, False)
    parser.Parse(b"", True)


@dataclass
class Numbering:
    """The numbers Word writes itself in front of the items of a list, which are not in the text.
    shortcut: only 1, 2, 3 at the first level, set on the paragraph; when keys with other lists turn up."""

    formats: dict[str, dict[str, str]] = field(
        default_factory=dict
    )  # abstract list -> start, numFmt, lvlText
    lists: dict[str, str] = field(default_factory=dict)  # list -> its abstract list
    restarts: dict[str, int] = field(default_factory=dict)
    last: dict[str, int] = field(default_factory=dict)
    _abstract: str = ""
    _list: str = ""
    _level: str = ""

    def start(self, name: str, attributes: Attributes) -> None:
        if name == "abstractNum":
            self._abstract, self._list = value(attributes, "abstractNumId"), ""
            self.formats[self._abstract] = {}
        elif name == "num":
            self._list = value(attributes, "numId")
        elif name == "abstractNumId":
            self.lists[self._list] = value(attributes)
        elif name in ("lvl", "lvlOverride"):
            self._level = value(attributes, "ilvl")
        elif name == "startOverride" and self._level == "0":
            self.restarts[self._list] = int(value(attributes))
        elif name in ("start", "numFmt", "lvlText") and self._level == "0" and not self._list:
            self.formats[self._abstract][name] = value(attributes)

    def label(self, number_id: str) -> str:
        """The label of the next item of this list."""
        abstract = self.lists.get(number_id, "")
        form = self.formats.get(abstract, {})
        if form.get("numFmt", "decimal") != "decimal" or "%1" not in form.get("lvlText", ""):
            return ""
        restart = self.restarts.pop(number_id, None)
        number = self.last.get(abstract, int(form.get("start", "1")) - 1) + 1 if restart is None else restart
        self.last[abstract] = number
        return form["lvlText"].replace("%1", str(number)) + " "


@dataclass
class Paragraph:
    parts: list[str] = field(default_factory=list)
    list_id: str = ""
    level: str = "0"


@dataclass
class Document:
    numbering: Numbering
    lines: list[KeyLine] = field(default_factory=list)
    paragraphs: list[Paragraph] = field(default_factory=list)  # a text box is a paragraph inside another
    tables: list[list[list[list[str]]]] = field(default_factory=list)  # rows of cells of lines
    in_text: bool = False

    def start(self, name: str, attributes: Attributes) -> None:
        if name == "p":
            self.paragraphs.append(Paragraph())
        elif name == "tbl":
            self.tables.append([])
        elif name == "tr":
            self.tables[-1].append([])
        elif name == "tc":
            self.tables[-1][-1].append([])
        elif self.paragraphs:
            paragraph = self.paragraphs[-1]
            if name == "t":
                self.in_text = True
            elif name == "numId":
                paragraph.list_id = value(attributes)
            elif name == "ilvl":
                paragraph.level = value(attributes)
            elif name in ("tab", "br", "cr", "noBreakHyphen"):
                paragraph.parts.append({"tab": " ", "noBreakHyphen": "-"}.get(name, "\n"))

    def text(self, data: str) -> None:
        if self.in_text:
            self.paragraphs[-1].parts.append(data)

    def end(self, name: str) -> None:
        if name == "t":
            self.in_text = False
        elif name == "p":
            paragraph = self.paragraphs.pop()
            label = self.numbering.label(paragraph.list_id) if paragraph.level == "0" else ""
            text = label + "".join(paragraph.parts)
            self.add([KeyLine(row, None, None, None) for row in text.split("\n")])
        elif name == "tbl":
            self.add(table_lines(self.tables.pop()))

    def add(self, lines: list[KeyLine]) -> None:
        lines = [line for line in lines if line.text.strip()]
        if self.tables:
            self.tables[-1][-1][-1].extend(line.text for line in lines)
        else:
            self.lines.extend(lines)


def table_lines(rows: list[list[list[str]]]) -> list[KeyLine]:
    """Each number with the answer in the cell after it, or below it when the numbers run along a row."""

    def number(cell: list[str]) -> str | None:
        found = BARE.fullmatch(tidy(cell[0])) if len(cell) == 1 else None
        return None if found is None else found.group().rstrip(" .):-")

    out: list[KeyLine] = []

    def add(name: str, answer: list[str], *, unsure: bool = False) -> None:
        out.append(KeyLine(f"{name}. {' '.join(answer)}", None, None, None, unsure=unsure or len(answer) > 1))

    remaining = iter(enumerate(rows))
    for at, row in remaining:
        numbers = {i: n for i, cell in enumerate(row) if (n := number(cell)) is not None}
        if counts_up(" ".join(numbers.values())) and at + 1 < len(rows) and len(rows[at + 1]) == len(row):
            for i, name in numbers.items():
                add(name, rows[at + 1][i])
            next(remaining)
            continue
        i = 0
        while i < len(row):
            name = numbers.get(i, "")
            if not name or i + 1 == len(row):
                out.extend(KeyLine(text, None, None, None) for text in row[i])
                i += 1
                continue
            end = i + 2
            while end < len(row) and end not in numbers:
                end += 1
            filled = [cell for cell in row[i + 1 : end] if cell]
            add(name, filled[0] if filled else [], unsure=len(filled) > 1)
            i = end
    return out


def docx_lines(path: Path) -> list[KeyLine]:
    """Lines have no page and no box: Word decides those when it shows the file."""
    if path.stat().st_size > MAX_FILE:
        raise PdfRejected("docx_too_large")
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            numbering = Numbering()
            if "word/numbering.xml" in names:
                read_part(archive, "word/numbering.xml", numbering.start)
            document = Document(numbering)
            main = next(name for name in names if MAIN_PART.fullmatch(name))
            read_part(archive, main, document.start, document.end, document.text)
    except PdfRejected:
        raise
    except Exception:
        # The text of the cause can hold a piece of the file, so it must not reach the crash log.
        raise PdfRejected("corrupt_docx") from None
    return document.lines


def inspect_docx(path: Path) -> PdfInfo:
    docx_lines(path)
    return PdfInfo(None, True, file_digest(path))
