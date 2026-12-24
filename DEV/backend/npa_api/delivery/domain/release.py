"""When a student may see the result of an attempt. The only place that decides it."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class ReleaseFacts:
    mode: str
    policy: str
    release_at: datetime | None
    due_at: datetime
    max_attempts: int
    this_attempt_final: bool
    own_final_count: int
    active_recipients: int  # a removed student who never started is not counted
    recipients_done: int
    open_attempts: int


def is_released(f: ReleaseFacts, now: datetime) -> bool:
    if not f.this_attempt_final:
        return False
    if f.mode == "practice":
        return True
    # An exam with more attempts never shows answers before the next attempt is used up or due.
    if f.max_attempts > 1 and f.own_final_count < f.max_attempts and now < f.due_at:
        return False
    if f.policy == "scheduled":
        return f.release_at is not None and now >= f.release_at and f.open_attempts == 0
    group_done = f.active_recipients > 0 and f.recipients_done >= f.active_recipients
    return group_done or (now >= f.due_at and f.open_attempts == 0)


def facts_of(row: dict[str, Any]) -> ReleaseFacts:
    """`row` has the shape of app.attempt_result_row."""
    g, k = row["assignment"], row["facts"]
    release_at = g["releaseAt"]
    return ReleaseFacts(
        mode=row["mode"],
        policy=g["releasePolicy"],
        release_at=datetime.fromisoformat(release_at) if release_at else None,
        due_at=datetime.fromisoformat(g["dueAt"]),
        max_attempts=g["maxAttempts"],
        this_attempt_final=row["status"] != "in_progress",
        own_final_count=k["ownFinal"],
        active_recipients=k["activeRecipients"],
        recipients_done=k["recipientsDone"],
        open_attempts=k["openAttempts"],
    )


def expected_at(f: ReleaseFacts) -> datetime:
    """When the student is told to come back. A group that finishes early may be released sooner."""
    return f.release_at if f.policy == "scheduled" and f.release_at is not None else f.due_at
