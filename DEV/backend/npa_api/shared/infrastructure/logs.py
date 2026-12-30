"""What may be written to the server log: no request content, whoever writes the line."""

import logging
import re
import traceback
from typing import Any

import psycopg

INVITE_PATH = re.compile(r"(/api/invites/)[^/?]+")


def hide_invite_codes(record: logging.LogRecord) -> bool:
    """uvicorn logs each request path, and the code in it lets anyone join the class."""
    if isinstance(record.args, tuple):
        record.args = tuple(INVITE_PATH.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args)
    return True


def type_name(err: BaseException) -> str:
    name = f"{type(err).__module__}.{type(err).__qualname__}"
    if isinstance(err, psycopg.Error):
        name = " ".join(filter(None, (name, err.sqlstate, err.diag.constraint_name)))
    return name


def describe(err: BaseException) -> str:
    """An error, the errors behind it and their frames. Never a message: PostgreSQL puts the row in it."""
    lines: list[str] = []
    seen: set[int] = set()
    todo: list[BaseException | None] = [err]
    while todo:
        e = todo.pop(0)
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        lines.append(type_name(e))
        for frame, line in traceback.walk_tb(e.__traceback__):
            lines.append(f"  {frame.f_code.co_filename}:{line} in {frame.f_code.co_qualname}")
        todo += [e.__cause__, e.__context__]
        if isinstance(e, BaseExceptionGroup):
            todo += e.exceptions
    return "\n".join(lines)


def safe_record(*args: Any, **kwargs: Any) -> logging.LogRecord:
    """A log record whose error, if it has one, is already written out by `describe`."""
    record = logging.LogRecord(*args, **kwargs)
    if record.name == "psycopg.pool" and isinstance(record.args, tuple):
        # Its lines hold the error itself, which can quote the password of a mistyped address.
        record.args = tuple(type_name(a) if isinstance(a, BaseException) else a for a in record.args)
    if record.name == "asyncio" and not record.args:
        # What follows the first line, or a `<`, is the repr of a task with the text of its error.
        record.msg = re.split(r"[\n<]", str(record.msg), maxsplit=1)[0]
    if record.exc_info and record.exc_info[1] is not None:
        err = record.exc_info[1]
        # uvicorn reports what `on_crash` has just logged in full.
        again = record.name == "uvicorn.error" and str(record.msg).startswith("Exception in ASGI application")
        record.exc_text = type_name(err) if again else describe(err)
    record.exc_info = None
    return record


def quiet_http_logs() -> None:
    """httpx logs each request URL at INFO, and URLs carry secrets, such as Google ID tokens."""
    logging.setLogRecordFactory(safe_record)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").addFilter(hide_invite_codes)
