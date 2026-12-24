"""Chat endpoint: read the request, call the use case, return its answer."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import Body
from ..application.chat import AnswerChat
from ..domain.chat import Message

router = APIRouter(route_class=GuardedRoute)

CHAT_LIMIT = 20


def get_use_case(request: Request) -> AnswerChat:
    use_case: AnswerChat = request.app.state.chat
    return use_case


# What the text may be is checked in the domain, after the guard: 422, not the 400 of a malformed body.
class ChatMessage(Body):
    role: Literal["user", "assistant"]
    text: str


class ChatBody(Body):
    messages: list[ChatMessage]


@router.post("/api/chat")
@access(("student",), limit=CHAT_LIMIT, per="user")
def chat(
    body: ChatBody, answer: Annotated[AnswerChat, Depends(get_use_case)], identity: IdentityDep
) -> dict[str, str]:
    return {"reply": answer(identity, [Message(m.role, m.text) for m in body.messages])}
