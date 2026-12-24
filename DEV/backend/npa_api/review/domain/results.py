"""What a result and a review show, and to whom."""

from datetime import datetime, timedelta
from typing import Literal

from ...shared.domain.identity import Role

REQUEUE_AFTER = timedelta(hours=1)  # one safety-net job per test per hour, however often the page polls


def may_see(role: Role, *, graded: bool, released: bool) -> bool:
    """The one gate of the result and the review. Only the student waits for the release."""
    return graded and (role != "student" or released)


def shown_status(role: Role, status: str) -> str:
    """Before the release a student is not told that the system handed the attempt in."""
    return "submitted" if role == "student" and status != "in_progress" else status


def counts_for_progress(*, number: int, mode: str, is_trial: bool) -> bool:
    return number == 1 and mode == "exam" and not is_trial


def lacks_explanation(*, prompt: str, has_key: bool, explained: bool) -> bool:
    """A question without text or without a key cannot be explained, so it lacks nothing."""
    return bool(prompt.strip()) and has_key and not explained


def may_ask_again(last_asked: datetime | None, now: datetime) -> bool:
    return last_asked is None or last_asked < now - REQUEUE_AFTER


def explanation_state(
    *, explained: bool, lacking: bool, generating: bool
) -> Literal["ready", "pending", "none"]:
    if explained:
        return "ready"
    return "pending" if lacking and generating else "none"
