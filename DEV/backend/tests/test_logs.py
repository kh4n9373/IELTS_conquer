"""What a log line says about an error: where it happened, never its text (#130)."""

import logging

import psycopg
import pytest

from npa_api.shared.infrastructure.logs import describe, quiet_http_logs
from npa_api.testing import TestDb

SECRET = "zorb-secret"


def refused(db: TestDb) -> None:
    with db.owner_pool.connection() as conn:
        conn.execute("insert into users (email, role) values (%s, 'nobody')", (f"{SECRET}@test.local",))


def chained(db: TestDb) -> None:
    try:
        refused(db)
    except psycopg.Error as err:
        raise ValueError(SECRET) from err


def while_handling(db: TestDb) -> None:
    try:
        refused(db)
    except psycopg.Error:
        {}[SECRET]


def hidden(db: TestDb) -> None:
    try:
        refused(db)
    except psycopg.Error:
        raise RuntimeError(SECRET) from None


def grouped(db: TestDb) -> None:
    errors: list[Exception] = []
    for fail in (chained, hidden):
        try:
            fail(db)
        except Exception as err:
            err.add_note(SECRET)
            errors.append(err)
    raise ExceptionGroup(SECRET, errors)


@pytest.mark.parametrize(
    ("fail", "types"),
    [
        (refused, []),
        (chained, ["builtins.ValueError"]),
        (while_handling, ["builtins.KeyError"]),
        (hidden, ["builtins.RuntimeError"]),
        (grouped, ["builtins.ExceptionGroup", "builtins.ValueError", "builtins.RuntimeError"]),
    ],
    ids=lambda v: getattr(v, "__name__", ""),
)
def test_every_error_of_a_chain_is_described_without_its_text(
    db: TestDb, fail: object, types: list[str]
) -> None:
    assert callable(fail)
    with pytest.raises(Exception) as caught:  # noqa: B017, PT011
        fail(db)
    text = describe(caught.value)
    assert SECRET not in text and "Failing row" not in text
    lines = text.splitlines()
    assert [line for line in lines if line.startswith("builtins.")] == types
    assert any(line.startswith("psycopg.errors.") and " 23502 " in f"{line} " for line in lines), text
    code = refused.__code__
    assert f"  {code.co_filename}:{code.co_firstlineno + 2} in refused" in lines


def test_errors_that_point_at_each_other_are_described_once() -> None:
    a, b = ValueError(), KeyError()
    a.__cause__, b.__context__ = b, a
    assert describe(a) == "builtins.ValueError\nbuiltins.KeyError"


def test_every_logger_writes_errors_that_way(caplog: pytest.LogCaptureFixture) -> None:
    """Also `log.exception`, as when a password link cannot be mailed, and libraries that log an error."""
    quiet_http_logs()
    try:
        raise OSError(SECRET)
    except OSError:
        logging.getLogger("npa.auth").exception("Could not send password link")
    assert SECRET not in caplog.text
    assert "Could not send password link\nbuiltins.OSError\n  " in caplog.text
