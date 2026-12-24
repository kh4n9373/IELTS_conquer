"""What a teacher may write on one question of an attempt."""

from typing import Literal

from ...shared.domain.errors import DomainError

Cause = Literal["vocabulary", "paraphrase", "trap", "grammar", "time", "spelling"]  # in display order


def check_question(*, status: str, in_test: bool) -> None:
    """A comment or a cause goes only on a question of a finished attempt."""
    if status == "in_progress":
        raise DomainError("attempt_not_final")
    if not in_test:
        raise DomainError("invalid_input")


def check_wrong(correct: bool | None) -> None:
    """A cause goes only on a question that the latest grading marks wrong. A blank answer is wrong.
    None: the question was not graded."""
    if correct is not False:
        raise DomainError("question_correct")


def shown_cause(cause: str | None, *, correct: bool) -> str | None:
    """Causes are read apart from the marks: a key correction in between must not tag a right answer."""
    return None if correct else cause
