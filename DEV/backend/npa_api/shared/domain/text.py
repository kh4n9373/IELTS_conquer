"""Checks on text that comes from outside."""

import re

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def storable(value: str) -> str:
    """PostgreSQL text cannot hold NUL, and lone surrogates cannot be encoded."""
    if "\x00" in value:
        raise ValueError("invalid text")
    try:
        value.encode()
    except UnicodeEncodeError as err:
        raise ValueError("invalid text") from err
    return value


def normalize_email(value: str) -> str:
    value = storable(value).strip().lower()
    if len(value) > 254 or not EMAIL_RE.fullmatch(value):
        raise ValueError("invalid email")
    return value
