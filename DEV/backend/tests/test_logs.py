"""What a log line says about an error: where it happened, never its text (#130)."""

import asyncio
import logging
import time

import psycopg
import pytest

from npa_api.shared.infrastructure.db import open_pool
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


def test_an_error_inside_a_log_line_is_named_without_its_text(caplog: pytest.LogCaptureFixture) -> None:
    """psycopg's pool writes the error into the line, and with it a password that has a wrong `%`."""
    quiet_http_logs()
    pool = open_pool("postgres://npa_app:zorb%zzsecret@127.0.0.1:1/npa")
    deadline = time.monotonic() + 10
    while "error connecting" not in caplog.text and time.monotonic() < deadline:
        time.sleep(0.05)
    pool.close()
    assert "zorb" not in caplog.text
    assert f"error connecting in '{pool.name}': psycopg.ProgrammingError" in caplog.text


def test_a_task_that_fails_unseen_is_logged_without_the_text_of_its_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    quiet_http_logs()

    async def fail() -> None:
        raise ValueError(SECRET)

    async def main() -> None:
        task = asyncio.create_task(fail())
        await asyncio.wait([task])
        del task  # nobody asks for its error, so asyncio logs it

    asyncio.run(main())
    [record] = [r for r in caplog.records if r.name == "asyncio" and r.levelname == "ERROR"]
    assert record.getMessage() == "Task exception was never retrieved"
    assert SECRET not in caplog.text
    assert "builtins.ValueError\n  " in caplog.text


def test_an_error_that_counts_as_false_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    class Empty(Exception):
        def __len__(self) -> int:
            return 0

    quiet_http_logs()
    try:
        raise Empty(SECRET)
    except Empty:
        logging.getLogger("npa.auth").exception("Failed")
    assert "Empty\n  " in caplog.text and SECRET not in caplog.text
