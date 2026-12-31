"""Turns key text into draft answers and decides what each one changes. Pure: no database, no PDF.
Everything imported stays unreviewed until a teacher checks it."""

import re
import unicodedata
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from typing import Literal

from ...shared.domain.answers import listed
from .answer_key import NUMBERED, StoredAnswer, normalize_answers, overlong, usable
from .regions import BBox
from .structure import Shape

MIN_CONFIDENCE = 0.90

START = re.compile(NUMBERED + r"(\S.*)")
NUMBER_ONLY = re.compile(r"([0-9]{1,3})\s*[.):-]")
NEXT_PAIR = re.compile(r"\s+" + NUMBERED + r"(?=\S)")
TRAILING_BARE = re.compile(r"\s([0-9]{1,3})\s*$")
TRAILING_MARKED = re.compile(r"(?:^|\s)[0-9]{1,3}\s*[.):-]\s*$")
LEADING_MARKED = re.compile(r"[0-9]{1,3}\s*[.):-]\s+\S")

MAX_LINE = 5000  # a longer line is a text, not a key
LABEL = r"(?:questions?|q|câu(?: hỏi)?)\.? ?"
FIRST_LABEL = re.compile(rf"{LABEL}(?=[0-9])", re.IGNORECASE)
MARKED_LABEL = re.compile(rf"(?<= ){LABEL}(?=[0-9]{{1,3}} ?[.):])", re.IGNORECASE)
OTHER_LABEL = re.compile(rf"(?:^| ){LABEL}[0-9]", re.IGNORECASE)
LONG_DASH = re.compile(r"^([0-9]{1,3}) ?[–—] (?=\S)")
NO_SPACE = re.compile(r"(?<!\S)([0-9]{1,3}[.):])(?=[^\W\d_])")  # "1.TRUE", but not "1.5 km"
JOIN = r" ?[-–—/&] ?"
BARE = re.compile(rf"([0-9]{{1,3}})(?:{JOIN}([0-9]{{1,3}}))? ?[.):-]?")
LETTERS_OF_RANGE = r"[A-Za-z](?:(?: ?[,;/&] ?| (?:and|và) | )[A-Za-z])*"
RANGE = re.compile(
    rf"(?<!\S)([0-9]{{1,3}}){JOIN}([0-9]{{1,3}})(?: ?[.):] ?| )({LETTERS_OF_RANGE})(?=$| [0-9])"
)
MOST_IN_RANGE = 10

TFNG = {"TRUE", "FALSE", "NOT GIVEN", "T", "F", "NG"}
YNNG = {"YES", "NO", "NOT GIVEN", "Y", "N", "NG"}
LETTER_TYPES = {"multiple_choice", "matching_features", "matching_information", "sentence_endings"}
LETTER = re.compile(r"[A-Za-z]")
ROMAN = re.compile(r"(?=.)M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})", re.IGNORECASE)


@dataclass(frozen=True)
class KeyLine:
    text: str
    page: int | None
    bbox: BBox | None
    confidence: float | None
    scanned: bool = False
    unsure: bool = False  # the reader of the file could not tell which text is the answer


@dataclass(frozen=True)
class KeyDraft:
    number: int
    answers: list[str]
    flagged: bool
    page: int | None
    bbox: BBox | None
    # Every number read from the same line or lines, including this one.
    line_numbers: frozenset[int] = frozenset()
    # Read from "21-22. B, D": which of the answers belongs to this number if the two are not one group.
    place: int | None = None


def tidy(text: str) -> str:
    """One way to write a line, whatever the file does with spaces, labels and dashes."""
    text = " ".join(unicodedata.normalize("NFC", text).split())
    if len(text) > MAX_LINE:
        return ""
    text = MARKED_LABEL.sub("", FIRST_LABEL.sub("", text, count=1) if FIRST_LABEL.match(text) else text)
    return NO_SPACE.sub(r"\1 ", LONG_DASH.sub(r"\1 - ", text))


def counts_up(text: str) -> bool:
    """Whether it is a row of question numbers, like "1 2 3 4"."""
    words = text.split()
    if len(words) < 3 or not all(re.fullmatch(r"[0-9]{1,3}", w) for w in words):
        return False
    return [int(w) for w in words] == list(range(int(words[0]), int(words[0]) + len(words)))


def split_pairs(text: str) -> list[tuple[int, str, bool]]:
    """Returns (number, raw answer, suspect). Only a larger number starts a new pair, so
    `23 platform 3` stays one answer. A numbered pair that is not larger marks the answer suspect, and so
    does a bare number after a marked one: `5. about 30 minutes`."""
    text = text.strip()
    if counts_up(text):
        return []
    empty = NUMBER_ONLY.fullmatch(text)
    if empty is not None:
        return [(int(empty.group(1)), "", False)]
    match = START.fullmatch(text)
    if match is None:
        return []
    current, rest, start, suspect = int(match.group(1)), match.group(2), 0, False
    pairs: list[tuple[int, str, bool]] = []
    marked = NUMBER_ONLY.match(text) is not None
    for found in NEXT_PAIR.finditer(rest):
        number = int(found.group(1))
        if number > current and (not marked or found.group().strip() != found.group(1)):
            pairs.append((current, rest[start : found.start()], suspect))
            current, start, suspect = number, found.end(), False
        else:
            suspect = True
    pairs.append((current, rest[start:], suspect))
    return pairs


def split_line(text: str) -> list[tuple[int, str, bool, int | None]]:
    """The pairs of a line, and the place of each number that shares its answers with others."""
    out: list[tuple[int, str, bool, int | None]] = []
    start = 0
    for found in RANGE.finditer(text):
        first, last = int(found.group(1)), int(found.group(2))
        if not 0 < last - first < MOST_IN_RANGE:
            continue
        out.extend((*pair, None) for pair in split_pairs(text[start : found.start()]))
        letters = re.findall(r"\b[A-Za-z]\b", found.group(3))
        clear = len({x.upper() for x in letters}) == len(letters) == last - first + 1
        for place, number in enumerate(range(first, last + 1)):
            out.append((number, "; ".join(letters) if clear else "", not clear, place if clear else None))
        start = found.end()
    out.extend((*pair, None) for pair in split_pairs(text[start:]))
    return out


def looks_misread(number: int, raw: str) -> bool:
    """A number with a separator at either end is a neighbouring question whose answer is missing.
    A bare trailing number is a real answer (`23 platform 3`) unless it is larger than the question."""
    bare = TRAILING_BARE.search(raw)
    return (
        LEADING_MARKED.match(raw) is not None
        or TRAILING_MARKED.search(raw) is not None
        or (bare is not None and int(bare.group(1)) > number)
        or raw.strip() == str(number + 1)  # "1 2" may be the numbers of two columns
        or OTHER_LABEL.search(raw) is not None
    )


def clean_answers(raw: str) -> tuple[list[str], bool]:
    """Returns the usable answers and whether anything had to be dropped."""
    parts = [part.strip() for part in raw.replace("\x00", "").split(";")]
    try:
        return normalize_answers(parts), False
    except ValueError:
        pass
    try:
        return normalize_answers([part for part in parts if part]), True
    except ValueError:
        return [], True


def low_confidence(line: KeyLine) -> bool:
    if not line.scanned:
        return False
    # Written this way round so NaN counts as low.
    return line.confidence is None or not line.confidence >= MIN_CONFIDENCE


def join_cells(lines: list[KeyLine]) -> list[KeyLine]:
    """Puts a number that stands alone together with the line after it: a table gives each cell its own line.
    It is unsure when another text follows, or when no number next to it was found the same way."""

    def bare(i: int, page: int | None) -> tuple[int, int] | None:
        if i >= len(lines) or lines[i].page != page:
            return None
        found = BARE.fullmatch(lines[i].text)
        return None if found is None else (int(found.group(1)), int(found.group(2) or found.group(1)))

    out: list[KeyLine] = []
    joined: dict[int, tuple[int, int]] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        number = bare(i, line.page)
        after = lines[i + 1] if i + 1 < len(lines) and lines[i + 1].page == line.page else None
        if number is None or after is None:
            out.append(line)
            i += 1
            continue
        following = bare(i + 2, line.page)
        goes_on = following is not None and following[0] == number[1] + 1
        if not goes_on and (bare(i + 1, line.page) or split_line(after.text)):
            out.append(line)
            i += 1
            continue
        third = lines[i + 2] if i + 2 < len(lines) and lines[i + 2].page == line.page else None
        loose = third is not None and following is None and not split_line(third.text)
        unsure = loose or line.unsure or after.unsure or low_confidence(line)
        joined[len(out)] = number
        out.append(
            replace(after, text=f"{line.text.rstrip(' .):-')}. {after.text}", unsure=unsure)
        )
        i += 2
    firsts, lasts = {a for a, _ in joined.values()}, {b for _, b in joined.values()}
    for at, (first, last) in joined.items():
        if last + 1 not in firsts and first - 1 not in lasts:
            out[at] = replace(out[at], unsure=True)
    return out


def parse_key_lines(lines: list[KeyLine]) -> list[KeyDraft]:
    """One draft per number. A repeated number keeps its first value and is flagged."""
    lines = join_cells([replace(line, text=text) for line in lines if (text := tidy(line.text))])
    drafts: dict[int, KeyDraft] = {}
    lines_of: dict[int, set[int]] = {}
    numbers_on: dict[int, set[int]] = {}
    repeated: set[int] = set()
    for index, line in enumerate(lines):
        for number, raw, suspect_pair, place in split_line(line.text):
            numbers_on.setdefault(index, set()).add(number)
            answers, dropped = clean_answers(raw)
            flagged = dropped or suspect_pair or line.unsure or looks_misread(number, raw)
            flagged = flagged or low_confidence(line)
            lines_of.setdefault(number, set()).add(index)
            if number not in drafts:
                drafts[number] = KeyDraft(number, answers, flagged, line.page, line.bbox, place=place)
                continue
            repeated.add(number)
            if not drafts[number].answers and answers:
                drafts[number] = KeyDraft(number, answers, True, line.page, line.bbox, place=place)
    # A repeat can mean a line was split wrongly, so its neighbours on that line are suspect too.
    suspect = {index for number in repeated for index in lines_of[number]}
    return [
        replace(
            draft,
            flagged=draft.flagged or bool(lines_of[number] & suspect),
            line_numbers=frozenset(n for index in lines_of[number] for n in numbers_on[index]),
        )
        for number, draft in sorted(drafts.items())
    ]


def fits_value(value: str, kind: str) -> bool:
    if kind == "tfng":
        return value.upper() in TFNG
    if kind == "ynng":
        return value.upper() in YNNG
    if kind in LETTER_TYPES:
        return LETTER.fullmatch(value) is not None
    if kind == "matching_headings":
        return ROMAN.fullmatch(value) is not None
    return True


def fits_question(answers: list[str], kind: str, word_limit: int | None) -> bool:
    if not answers:
        return False
    return all(
        fits_value(answer, kind) and (word_limit is None or len(answer.split()) <= word_limit)
        for answer in answers
    )


def for_question(draft: KeyDraft, grouped: Collection[int]) -> KeyDraft:
    """Two questions graded together each take both letters. Otherwise each has its own, which is a guess."""
    if draft.place is None or draft.number in grouped:
        return draft
    return replace(draft, answers=[draft.answers[draft.place]], flagged=True)


# Why a teacher must look at an answer. `unfit`: not what this type of question takes. `too_long`: over the
# word limit. `unsure`: the file can be read in another way.
Doubt = Literal["unfit", "too_long", "unsure"]


def doubt(draft: KeyDraft, questions: Mapping[int, Shape], grouped: Collection[int] = ()) -> Doubt | None:
    kind, word_limit, options = questions[draft.number]
    if not fits_question(draft.answers, kind, None):
        return "unfit"
    limit = None if listed(kind, options) else word_limit  # an option of a list is picked whole
    if not fits_question(draft.answers, kind, limit):
        return "too_long"
    if not usable(kind, options, draft.answers, draft.number in grouped):
        return "unfit"
    # A number that is no question here was probably part of an answer, which is now cut short.
    cut_short = bool(draft.line_numbers - questions.keys())
    if draft.flagged or cut_short or overlong(questions[draft.number], draft.answers):
        return "unsure"
    return None


# `unmatched`: the test has no such question. `keep`: the teacher's answer stays. `conflict`: it stays too,
# but the file says something else. `empty`: the file shows no answer. `fill`: the answer is stored.
Decision = Literal["unmatched", "keep", "conflict", "empty", "fill", "fill_flagged"]


def decide(
    draft: KeyDraft,
    questions: Mapping[int, Shape],
    stored: StoredAnswer | None,
    grouped: Collection[int] = (),
) -> Decision:
    """`stored` is the answer the key already has for this number."""
    if draft.number not in questions:
        return "unmatched"
    if stored is not None and stored.reviewed:
        return "keep" if stored.answers == draft.answers else "conflict"
    if stored is not None and stored.origin == "manual":
        return "keep"
    if not draft.answers:
        return "empty"
    return "fill" if doubt(draft, questions, grouped) is None else "fill_flagged"
