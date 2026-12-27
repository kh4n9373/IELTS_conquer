"""What third-party libraries may write to the server log."""

import logging
import re

INVITE_PATH = re.compile(r"(/api/invites/)[^/?]+")


def hide_invite_codes(record: logging.LogRecord) -> bool:
    """uvicorn logs each request path, and the code in it lets anyone join the class."""
    if isinstance(record.args, tuple):
        record.args = tuple(INVITE_PATH.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args)
    return True


def quiet_http_logs() -> None:
    """httpx logs each request URL at INFO, and URLs carry secrets: Google ID tokens, signed OCR results."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").addFilter(hide_invite_codes)
