"""What the AI part needs from outside. `bootstrap.py` and `worker.py` supply the real thing."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from ...shared.domain.identity import Identity
from ..domain.explanations import Explanation, Item, Stored

Code = Literal["rate_limited", "provider_error", "bad_reply", "quota_exceeded"]
# (prompt, JSON schema of the reply) -> the reply. Every call costs money.
Llm = Callable[[str, dict[str, Any]], dict[str, Any]]
# (system prompt, [{"role": "user" | "assistant", "content": text}]) -> plain-text reply.
Chat = Callable[[str, list[dict[str, str]]], str]


class LlmError(Exception):
    def __init__(self, code: Code) -> None:
        super().__init__(code)
        self.code: Code = code


@dataclass(frozen=True)
class ChatWork:
    """One transaction under the student's identity. Both answers belong to other contexts."""

    allows_ai: Callable[[], bool]
    # Whether the student has an attempt in progress with a deadline at this moment or later.
    has_open_attempt: Callable[[datetime], bool]


BeginChat = Callable[[Identity], AbstractContextManager[ChatWork]]


@dataclass(frozen=True)
class Claim:
    """One attempt at a job. A later attempt has another number, which is how an old one is kept out."""

    id: UUID
    test_id: UUID
    teacher_id: UUID
    attempts: int

    @property
    def identity(self) -> Identity:
        return Identity(self.teacher_id, "teacher", self.teacher_id)


class ClaimedJob(Protocol):
    """One transaction under the identity of the teacher who owns the job, about the test of that job."""

    def questions(self) -> list[Item]:
        """Those with text and an approved answer, in order."""
        ...

    def stored(self, items: list[Item]) -> dict[UUID, Stored]: ...

    def hold_key(self) -> None:
        """A key correction holds the test row for update, so none can land between our check and commit.

        Lock order everywhere: tests, then explain_jobs.
        """
        ...

    def finish(self, now: datetime) -> bool:
        """False when this attempt no longer owns the job. Then nothing may be saved."""
        ...

    def save(self, written: list[tuple[Item, Explanation]]) -> None:
        """Each text with the question as it was read for it. Never replaces the teacher's own text."""
        ...

    def queue_next(self) -> None:
        """Another job for the same test, unless one is waiting or running."""
        ...


BeginJob = Callable[[Claim], AbstractContextManager[ClaimedJob]]
# (job, new state, code, when to try again, now), in a transaction of its own.
GiveBack = Callable[[Claim, str, Code, datetime | None, datetime], None]
