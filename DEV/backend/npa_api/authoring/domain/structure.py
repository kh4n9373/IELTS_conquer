"""The questions of a test, compared and grouped. Pure: no database, no HTTP."""

from collections.abc import Mapping, Sequence
from typing import Any

from ...shared.domain.errors import DomainError

# What an answer depends on: question type, word limit, options.
Shape = tuple[str, int | None, list[str]]
MAX_IMPORTED = 100  # the highest number in an imported document, and in the test it is added to


def require_room(last: int, added: int) -> None:
    """Imported questions are numbered after the last one."""
    if last + added > MAX_IMPORTED:
        raise DomainError("too_many_questions")


def changed_questions(old: Mapping[int, Shape], new: Mapping[int, Shape]) -> list[int]:
    """Questions kept under another shape: their reviewed answer may no longer be right.
    Changed options can change what a reviewed letter means, so they count too."""
    return [n for n, shape in old.items() if n in new and new[n] != shape]


def ranges_of(questions: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Runs of consecutive numbers with the same type, word limit and answer group."""
    out: list[dict[str, Any]] = []
    for q in questions:
        last = out[-1] if out else None
        if (
            last is not None
            and last["to"] + 1 == q["number"]
            and last["questionType"] == q["questionType"]
            and last["wordLimit"] == q["wordLimit"]
            and last["answerGroup"] == q["answerGroup"]
        ):
            last["to"] = q["number"]
        else:
            out.append(
                {
                    "from": q["number"],
                    "to": q["number"],
                    "questionType": q["questionType"],
                    "wordLimit": q["wordLimit"],
                    "answerGroup": q["answerGroup"],
                }
            )
    return out
