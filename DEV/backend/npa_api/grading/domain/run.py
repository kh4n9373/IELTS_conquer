"""One attempt in, its marks and score out."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ...shared.domain.answers import RuleSet
from .band import BAND_TABLE_VERSION, band_for
from .rules import GradableQuestion, Mark, grade


@dataclass(frozen=True)
class AnswerSheet:
    """What one attempt is graded on. `key_version_id` is None while the test has no approved key."""

    key_version_id: str | None
    rules: RuleSet
    test_type: str
    questions: Sequence[GradableQuestion]
    answers: Mapping[int, str]


@dataclass(frozen=True)
class GradingRun:
    key_version_id: str
    rules: RuleSet
    test_type: str
    correct: int
    total: int
    percent: float
    band: str | None
    band_table_version: str | None
    marks: Sequence[Mark]


def grade_attempt(sheet: AnswerSheet) -> GradingRun:
    if sheet.key_version_id is None:
        raise RuntimeError("no approved key")
    marks = grade(sheet.questions, sheet.answers, sheet.rules)
    correct, total = sum(m.correct for m in marks), len(marks)
    band = band_for(correct, total, sheet.test_type)
    return GradingRun(
        key_version_id=sheet.key_version_id,
        rules=sheet.rules,
        test_type=sheet.test_type,
        correct=correct,
        total=total,
        percent=round(correct * 100 / total, 2) if total else 0,
        band=band,
        band_table_version=BAND_TABLE_VERSION if band else None,
        marks=marks,
    )
