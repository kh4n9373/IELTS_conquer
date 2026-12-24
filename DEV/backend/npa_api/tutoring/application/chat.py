"""Student chat with the AI. Nothing is stored or logged."""

from dataclasses import dataclass

from ...delivery.domain.attempt import grace_cutoff
from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.chat import SYSTEM, Message, check_conversation
from .ports import BeginChat, Chat, LlmError


@dataclass(frozen=True)
class AnswerChat:
    begin: BeginChat
    now: Clock
    chat: Chat | None  # None when no provider is configured

    def __call__(self, identity: Identity, messages: list[Message]) -> str:
        check_conversation(messages)
        with self.begin(identity) as work:
            if not work.allows_ai():
                raise DomainError("ai_consent_required")
            # As openAttempts in app.attempt_result_row: an overdue attempt may not be settled yet.
            if work.has_open_attempt(grace_cutoff(self.now())):
                raise DomainError("exam_in_progress")
        # From here on no connection is held: the provider may take long.
        if self.chat is None:
            raise DomainError("chat_unavailable")
        try:
            return self.chat(SYSTEM, [{"role": m.role, "content": m.text} for m in messages])
        except LlmError as err:
            raise DomainError(err.code) from None
