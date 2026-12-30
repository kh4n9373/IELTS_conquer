"""Student chat with the AI. Nothing is stored or logged."""

from dataclasses import dataclass
from datetime import datetime

from ...delivery.domain.attempt import grace_cutoff
from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.chat import SYSTEM, Message, check_conversation
from .ports import BeginChat, Chat, ChatWork, LlmError


def check_no_open_attempt(work: ChatWork, now: datetime) -> None:
    # As openAttempts in app.attempt_result_row: an overdue attempt may not be settled yet.
    if work.has_open_attempt(grace_cutoff(now)):
        raise DomainError("exam_in_progress")


def check_may_chat(work: ChatWork, now: datetime) -> None:
    if not work.allows_ai():
        raise DomainError("ai_consent_required")
    check_no_open_attempt(work, now)


@dataclass(frozen=True)
class AnswerChat:
    begin: BeginChat
    now: Clock
    chat: Chat | None  # None when no provider is configured
    enabled: bool

    @property
    def available(self) -> bool:
        return self.enabled and self.chat is not None

    def __call__(self, identity: Identity, messages: list[Message]) -> str:
        if not self.enabled:
            raise DomainError("chat_unavailable")
        check_conversation(messages)
        with self.begin(identity) as work:
            check_may_chat(work, self.now())
        # From here on no connection is held: the provider may take long.
        if self.chat is None:
            raise DomainError("chat_unavailable")
        try:
            return self.chat(SYSTEM, [{"role": m.role, "content": m.text} for m in messages])
        except LlmError as err:
            raise DomainError(err.code) from None
