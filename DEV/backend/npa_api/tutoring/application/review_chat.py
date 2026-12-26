"""Answers a student's questions about one released attempt. Stores nothing and logs no text."""

import logging
from dataclasses import dataclass
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ...shared.domain.text import storable
from ..domain.chat import Message, check_conversation
from ..domain.review_chat import SYSTEM, Withheld, build, check_reply, quotable
from .chat import check_may_chat, check_no_open_attempt
from .ports import BeginChat, Chat, LlmError, ReadReview

log = logging.getLogger("npa.chat")


@dataclass(frozen=True)
class AnswerReviewChat:
    begin: BeginChat
    now: Clock
    chat: Chat | None  # None when no provider is configured
    read_review: ReadReview
    enabled: bool

    @property
    def available(self) -> bool:
        return self.enabled and self.chat is not None

    def __call__(self, identity: Identity, attempt_id: UUID, messages: list[Message]) -> str:
        if not self.enabled:
            raise DomainError("review_chat_off")
        check_conversation(messages)
        with self.begin(identity) as work:
            check_may_chat(work, self.now())
        review = self.read_review(identity, attempt_id)
        if not review["released"]:
            raise DomainError("result_not_released")
        if self.chat is None:
            raise DomainError("chat_unavailable")
        with self.begin(identity) as work:
            passages, name = work.passages(attempt_id), work.display_name()
        # No connection is held here: the provider may take long.
        reply = self._ask(self.chat, build(messages, review["items"], passages, name))
        with self.begin(identity) as work:
            check_no_open_attempt(work, self.now())  # one may have started meanwhile
        try:
            return check_reply(reply, quotable(review["items"], passages, name))
        except Withheld as err:
            log.warning("review chat withheld: %s", err.reason)
            raise

    def _ask(self, chat: Chat, messages: list[dict[str, str]]) -> str:
        try:
            return storable(chat(SYSTEM, messages))
        except LlmError as err:
            raise DomainError(err.code) from None
        except Exception as err:  # Exception text can hold the messages or the reply, so it is dropped.
            log.error("review chat provider crashed: %s", type(err).__name__)
            raise DomainError("provider_error") from None
