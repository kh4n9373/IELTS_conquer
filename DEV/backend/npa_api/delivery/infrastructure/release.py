"""Reads the release facts out of what the database returns."""

from datetime import datetime
from typing import Any

from ..domain.release import ReleaseFacts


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
