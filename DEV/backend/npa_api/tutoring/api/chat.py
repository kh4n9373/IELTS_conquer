"""Chat endpoints: read the request, call the use case, return its answer."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import Body
from ..application.chat import AnswerChat
from ..application.review_chat import AnswerReviewChat
from ..domain.chat import Message

router = APIRouter(route_class=GuardedRoute)

CHAT_LIMIT = 20
REVIEW_CHAT_LIMIT = 10


def get_use_case(request: Request) -> AnswerChat:
    use_case: AnswerChat = request.app.state.chat
    return use_case


def get_review_use_case(request: Request) -> AnswerReviewChat:
    use_case: AnswerReviewChat = request.app.state.review_chat
    return use_case


# What the text may be is checked in the domain, after the guard: 422, not the 400 of a malformed body.
class ChatMessage(Body):
    role: Literal["user", "assistant"]
    text: str


class ChatBody(Body):
    messages: list[ChatMessage]

    def conversation(self) -> list[Message]:
        return [Message(m.role, m.text) for m in self.messages]


@router.get("/api/chat/config")
@access(("student",))
def chat_config(
    review: Annotated[AnswerReviewChat, Depends(get_review_use_case)],
    general: Annotated[AnswerChat, Depends(get_use_case)],
) -> dict[str, bool]:
    return {"reviewEnabled": review.available, "chatEnabled": general.available}


@router.post("/api/chat")
@access(("student",), limit=CHAT_LIMIT, per="user")
def chat(
    body: ChatBody, answer: Annotated[AnswerChat, Depends(get_use_case)], identity: IdentityDep
) -> dict[str, str]:
    return {"reply": answer(identity, body.conversation())}


@router.post("/api/attempts/{id}/chat")
@access(("student",), limit=REVIEW_CHAT_LIMIT, per="user")
def review_chat(
    id: UUID,
    body: ChatBody,
    answer: Annotated[AnswerReviewChat, Depends(get_review_use_case)],
    identity: IdentityDep,
) -> Any:
    reply = answer(identity, id, body.conversation())
    return JSONResponse({"reply": reply}, headers={"Cache-Control": "no-store"})
