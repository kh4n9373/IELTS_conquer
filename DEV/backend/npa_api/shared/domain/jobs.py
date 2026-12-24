"""When a failed background job runs again. One schedule for every kind of job the worker runs."""

from datetime import datetime, timedelta
from typing import Literal

MAX_ATTEMPTS = 3
RETRY_SECONDS = {1: 60, 2: 300}
QUOTA_RETRY_SECONDS = 3600
IDLE_SECONDS = 5  # between two looks at an empty queue


def after_failure(
    attempt: int, code: str, now: datetime
) -> tuple[Literal["failed", "queued"], datetime | None]:
    """The state of the job after this attempt, and when it may be claimed again."""
    if attempt >= MAX_ATTEMPTS:
        return "failed", None
    delay = QUOTA_RETRY_SECONDS if code == "quota_exceeded" else RETRY_SECONDS[attempt]
    return "queued", now + timedelta(seconds=delay)
