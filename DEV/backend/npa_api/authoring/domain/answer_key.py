"""The rules of an answer key (Bảng đáp án). Pure: no database, no HTTP."""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from ...shared.domain.answers import MAX_ANSWER, listed, pickable, split_letters
from ...shared.domain.errors import DomainError
from ...shared.domain.text import storable
from .structure import Shape

Origin = Literal["manual", "text_layer", "scan"]
MAX_ANSWERS = 20
LONG_WRITTEN = 100  # a longer answer is an option of a list, or an answer with its explanation

# "1. E", "1) E", "1: E", "1 - E", "1 E". Whitespace must follow, so "12" and "1.5 km" are not pairs.
NUMBERED = r"([0-9]{1,3})(?:\s*[.):-]\s+|\s+)(?![.):\-–—])"
LINE = re.compile(NUMBERED + r"(.+)")


@dataclass(frozen=True)
class AnswerKey:
    """One version of a test's key."""

    id: UUID
    version: int
    approved_at: datetime | None

    def require_unapproved(self) -> None:
        if self.approved_at is not None:
            raise DomainError("test_locked")

    def require_version(self, seen: int) -> None:
        """A correction starts from the version the teacher saw."""
        if self.version != seen:
            raise DomainError("key_changed")


@dataclass(frozen=True)
class Correction:
    """Who last decided on an answer: typed it in either step, approved it on the key page or imported it.
    `page` and `number`: which open page, and when in that page's own count. None: a file import, or a page
    too old to say. `revision` counts the changes made outside the Questions step, 0 for one made in it.

    Two decisions of one page: the later one stands, whatever arrives last. Between two pages nobody knows
    which is newer: the last to arrive is written. It waits for a review if its page had not
    seen the other."""

    revision: int
    page: int | None = None
    number: int | None = None

    def known_to(self, page: int, number: int, revision: int) -> bool:
        """Whether an answer typed on `page` at `number`, which had read the key at `revision`, came later."""
        if self.page == page and self.number is not None:
            return number >= self.number
        return revision >= self.revision

    def replaces(self, page: int, number: int) -> bool:
        """Whether this is the same decision as number `number` of `page`, or a later one of that page."""
        return self.page == page and self.number is not None and self.number >= number

    def replaced_by(self, page: int, number: int) -> bool:
        return self.page == page and self.number is not None and self.number < number


@dataclass(frozen=True)
class StoredAnswer:
    """What the key holds for one question."""

    answers: list[str]
    origin: Origin | Literal["import"]
    reviewed: bool
    correction: Correction | None = None


def require_questions(numbers: Collection[int], questions: Collection[int]) -> None:
    """An answer belongs to a question of the test."""
    if not set(numbers) <= set(questions):
        raise DomainError("invalid_input")


def usable(kind: str, options: Sequence[str], accepted: Sequence[str], grouped: bool) -> bool:
    """Whether the answer is one of the options, and several letters are not typed as alternatives.
    `grouped`: graded together with another question, so each box may take either letter."""
    return pickable(kind, options, accepted) and (grouped or not split_letters(kind, accepted))


def require_usable(
    answers: Mapping[int, list[str]], questions: Mapping[int, Shape], grouped: Collection[int]
) -> None:
    for number, accepted in answers.items():
        kind, _, options = questions[number]
        if not usable(kind, options, accepted, number in grouped):
            raise DomainError("answer_not_option")


def overlong(shape: Shape, answers: Collection[str]) -> bool:
    """Whether a teacher must look at these one by one: a long answer that is none of the options."""
    kind, _, options = shape
    long = [a for a in answers if len(a) > LONG_WRITTEN]
    return any(not listed(kind, options) or not pickable(kind, options, [a]) for a in long)


def require_as_seen(stored: Mapping[int, StoredAnswer], seen: Mapping[int, list[str]]) -> None:
    """A teacher reviews the answers they saw. One that differs, even in order or case, refuses them all."""
    if not seen.keys() <= stored.keys():
        raise DomainError("invalid_input")
    if any(stored[number].answers != answers for number, answers in seen.items()):
        raise DomainError("key_changed")


def changed_answers(
    stored: Mapping[int, StoredAnswer], sent: Mapping[int, list[str]]
) -> dict[int, list[str]]:
    """What a correction really changes. The same answers in another order are a change."""
    changes = {n: answers for n, answers in sent.items() if n not in stored or stored[n].answers != answers}
    if not changes:
        raise DomainError("key_unchanged")
    return changes


def split_sent(sent: Mapping[int, list[str] | None]) -> tuple[dict[int, list[str]], list[int]]:
    """Answers sent beside their questions: the ones to store and the numbers to clear.
    None leaves the stored answer alone, an empty list clears it."""
    typed = {n: answers for n, answers in sent.items() if answers}
    return typed, [n for n, answers in sent.items() if answers is not None and not answers]


def normalize_answers(answers: Sequence[str]) -> list[str]:
    """Trims, drops case-insensitive duplicates (first spelling wins) and enforces the limits."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in answers:
        answer = storable(raw).strip()
        if not answer or len(answer) > MAX_ANSWER:
            raise ValueError("invalid answer")
        if answer.casefold() not in seen:
            seen.add(answer.casefold())
            out.append(answer)
    if not out or len(out) > MAX_ANSWERS:
        raise ValueError("invalid answer count")
    return out


def parse_pasted_key(text: str) -> dict[int, list[str]]:
    """Parses lines like `23. three; platform three; 3`. Raises ValueError on anything else."""
    parsed: dict[int, list[str]] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        match = LINE.fullmatch(line.strip())
        if match is None:
            raise ValueError("unreadable line")
        number = int(match.group(1))
        if number < 1 or number in parsed:
            raise ValueError("invalid or repeated number")
        parsed[number] = normalize_answers(match.group(2).split(";"))
    if not parsed:
        raise ValueError("empty key")
    return parsed
