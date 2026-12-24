"""Rules of background jobs and of reading a file, without a database."""

from datetime import UTC, datetime, timedelta

import pytest

from npa_api.authoring.domain.asset import AssetKind
from npa_api.authoring.domain.key_import import KeyLine
from npa_api.authoring.domain.ocr import (
    OcrError,
    OcrLine,
    OcrPage,
    clean_pages,
    found_answers,
    is_locked,
    key_lines,
    takes_questions,
    text_layer_rows,
)
from npa_api.authoring.domain.test import Status
from npa_api.shared.domain.jobs import after_failure

NOW = datetime(2026, 12, 24, tzinfo=UTC)


@pytest.mark.parametrize(
    ("attempt", "code", "seconds"),
    [
        (1, "provider_error", 60),
        (2, "provider_error", 300),
        (1, "quota_exceeded", 3600),
        (2, "quota_exceeded", 3600),
        (1, "rate_limited", 60),
    ],
)
def test_a_failed_job_is_queued_again(attempt: int, code: str, seconds: int) -> None:
    assert after_failure(attempt, code, NOW) == ("queued", NOW + timedelta(seconds=seconds))


@pytest.mark.parametrize("code", ["provider_error", "quota_exceeded"])
def test_the_third_failure_is_the_last(code: str) -> None:
    assert after_failure(3, code, NOW) == ("failed", None)


@pytest.mark.parametrize(
    ("kind", "status", "locked"),
    [
        ("student_pdf", "draft", False),
        ("student_pdf", "published", False),
        ("student_pdf", "archived", True),
        ("key_source", "draft", False),
        ("key_source", "published", True),
        ("key_source", "archived", True),
    ],
)
def test_which_tests_no_longer_take_a_file(kind: AssetKind, status: Status, locked: bool) -> None:
    assert is_locked(kind, status) is locked


def test_parsed_questions_only_fill_an_empty_draft() -> None:
    assert takes_questions("draft", has_questions=False)
    assert not takes_questions("draft", has_questions=True)
    assert not takes_questions("published", has_questions=False)


@pytest.mark.parametrize(
    ("counted", "found"), [("filled", True), ("flagged", True), ("kept", True), ("unmatched", False)]
)
def test_a_scan_that_only_has_unknown_questions_found_nothing(counted: str, found: bool) -> None:
    counts = {"filled": 0, "flagged": 0, "kept": 0, "unmatched": 0} | {counted: 1}
    assert found_answers(counts) is found


def page(number: int, *texts: str) -> OcrPage:
    return OcrPage(number, "\n".join(texts), [OcrLine(t, None, 0.5) for t in texts])


@pytest.mark.parametrize("numbers", [[], [1], [0, 1], [1, 3], [2, 2], [1, 2, 3]])
def test_a_scan_with_missing_or_unknown_pages_is_not_finished(numbers: list[int]) -> None:
    with pytest.raises(OcrError) as caught:
        clean_pages([page(n, "x") for n in numbers], 2)
    assert caught.value.code == "bad_result"


def test_pages_and_lines_lose_what_the_database_cannot_store() -> None:
    pages = [page(2, "b"), page(1, "a\x00", "c")]
    assert clean_pages(pages, 2) == [(2, "b"), (1, "a\nc")]
    assert key_lines(pages) == [
        KeyLine("a", 1, None, 0.5, scanned=True),
        KeyLine("c", 1, None, 0.5, scanned=True),
        KeyLine("b", 2, None, 0.5, scanned=True),
    ]
    for read in (lambda p: clean_pages(p, 1), key_lines):
        with pytest.raises(OcrError):
            read([page(1, "\ud800")])


def test_text_layer_rows_follow_the_page_count() -> None:
    lines = [KeyLine("a", 1, None, None), KeyLine("b\x00", 1, None, None), KeyLine("z", 9, None, None)]
    assert text_layer_rows(lines, 2) == [(1, "a\nb"), (2, "")]
