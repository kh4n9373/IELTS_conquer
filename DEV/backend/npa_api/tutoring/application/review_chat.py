"""Answers a student's questions about one released attempt. Stores nothing and logs no text."""

import logging
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ...shared.domain.text import storable
from ..domain.chat import Message, check_conversation
from ..domain.review_chat import SYSTEM, Withheld, ask_again, build, check_reply, quotable
from .chat import check_may_chat, check_no_open_attempt
from .ports import BeginChat, Chat, LlmError, ReadReview

log = logging.getLogger("npa.chat")

# Asking may take 40 seconds: 20 for each provider. After a slow first reply there is no second one, so a
# student waits up to 55 seconds, and a proxy or browser that gives up after 60 does not cut in.
ASK_AGAIN_WITHIN = timedelta(seconds=15)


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
        asked = build(messages, review["items"], passages, name)
        reply = self._answer(self.chat, asked, quotable(review["items"], passages, name))
        with self.begin(identity) as work:
            check_no_open_attempt(work, self.now())  # one may have started meanwhile
        if isinstance(reply, Withheld):
            raise reply
        return reply

    def _answer(self, chat: Chat, messages: list[dict[str, str]], sources: list[str]) -> str | Withheld:
        """The reply as the student may see it. One that is withheld is asked for once more."""
        started = self.now()
        reply = self._ask(chat, messages)
        try:
            return check_reply(reply, sources)
        except Withheld as err:
            withheld = err
        if self.now() - started > ASK_AGAIN_WITHIN:
            log.warning("review chat withheld: %s; no time to ask again", withheld.reason)
            return withheld
        shown, result = None, "shown"
        try:
            again = self._ask(chat, ask_again(messages, reply, withheld.reason, sources))
            shown = check_reply(again, sources)
        except Withheld as err:
            result = err.reason
        except DomainError as err:
            result = err.code
        log.warning("review chat withheld: %s; asked again: %s", withheld.reason, result)
        return withheld if shown is None else shown

    def _ask(self, chat: Chat, messages: list[dict[str, str]]) -> str:
        try:
            return storable(chat(SYSTEM, messages))
        except LlmError as err:
            raise DomainError(err.code) from None
        except Exception as err:  # Exception text can hold the messages or the reply, so it is dropped.
            log.error("review chat provider crashed: %s", type(err).__name__)
            raise DomainError("provider_error") from None
