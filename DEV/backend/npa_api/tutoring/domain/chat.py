"""What a student may send to the chat, and what the AI is told first."""

from dataclasses import dataclass
from typing import Literal

from ...shared.domain.errors import DomainError
from ...shared.domain.text import storable

MAX_MESSAGES = 20
MAX_CHARS = 1000
SYSTEM = (
    "You are the IELTS study assistant of PANXG English, helping Vietnamese students. "
    "Answer briefly and clearly. Reply in the language of the student's last message "
    "(Vietnamese or English). Stay on English learning and IELTS."
)


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    text: str


def _valid(messages: list[Message]) -> bool:
    if not 1 <= len(messages) <= MAX_MESSAGES or messages[-1].role != "user":
        return False
    try:
        return all(0 < len(storable(m.text).strip()) and len(m.text) <= MAX_CHARS for m in messages)
    except ValueError:
        return False


def check_conversation(messages: list[Message]) -> None:
    if not _valid(messages):
        raise DomainError("invalid_chat")
