"""Turns key text into draft answers and decides what each one changes. Pure: no database, no PDF.
Everything imported stays unreviewed until a teacher checks it."""

import re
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


@dataclass(frozen=True)
class KeyDraft:
    number: int
    answers: list[str]
    flagged: bool
    page: int | None
    bbox: BBox | None
    # Every number read from the same line or lines, including this one.
    line_numbers: frozenset[int] = frozenset()


def split_pairs(text: str) -> list[tuple[int, str, bool]]:
    """Returns (number, raw answer, suspect). Only a larger number starts a new pair, so
    `23 platform 3` stays one answer. A numbered pair that is not larger marks the answer suspect."""
    text = text.strip()
    empty = NUMBER_ONLY.fullmatch(text)
    if empty is not None:
        return [(int(empty.group(1)), "", False)]
    match = START.fullmatch(text)
    if match is None:
        return []
    current, rest, start, suspect = int(match.group(1)), match.group(2), 0, False
    pairs: list[tuple[int, str, bool]] = []
    for found in NEXT_PAIR.finditer(rest):
        number = int(found.group(1))
        if number > current:
            pairs.append((current, rest[start : found.start()], suspect))
            current, start, suspect = number, found.end(), False
        else:
            suspect = True
    pairs.append((current, rest[start:], suspect))
    return pairs


def looks_misread(number: int, raw: str) -> bool:
    """A number with a separator at either end is a neighbouring question whose answer is missing.
    A bare trailing number is a real answer (`23 platform 3`) unless it is larger than the question."""
    bare = TRAILING_BARE.search(raw)
    return (
        LEADING_MARKED.match(raw) is not None
        or TRAILING_MARKED.search(raw) is not None
        or (bare is not None and int(bare.group(1)) > number)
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


def parse_key_lines(lines: list[KeyLine]) -> list[KeyDraft]:
    """One draft per number. A repeated number keeps its first value and is flagged."""
    drafts: dict[int, KeyDraft] = {}
    lines_of: dict[int, set[int]] = {}
    numbers_on: dict[int, set[int]] = {}
    repeated: set[int] = set()
    for index, line in enumerate(lines):
        for number, raw, suspect_pair in split_pairs(line.text):
            numbers_on.setdefault(index, set()).add(number)
            answers, dropped = clean_answers(raw)
            flagged = dropped or suspect_pair or looks_misread(number, raw) or low_confidence(line)
            lines_of.setdefault(number, set()).add(index)
            if number not in drafts:
                drafts[number] = KeyDraft(number, answers, flagged, line.page, line.bbox)
                continue
            repeated.add(number)
            if not drafts[number].answers and answers:
                drafts[number] = KeyDraft(number, answers, True, line.page, line.bbox)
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
    kind, word_limit, options = questions[draft.number]
    # A number that is no question here was probably part of an answer, which is now cut short.
    cut_short = bool(draft.line_numbers - questions.keys())
    limit = None if listed(kind, options) else word_limit  # an option of a list is picked whole
    fits = fits_question(draft.answers, kind, limit) and usable(
        kind, options, draft.answers, draft.number in grouped
    )
    if draft.flagged or cut_short or not fits or overlong(questions[draft.number], draft.answers):
        return "fill_flagged"
    return "fill"
