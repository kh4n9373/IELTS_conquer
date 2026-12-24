"""Student chat with the LLM (Groq, then Gemini). Nothing is stored or logged."""

from typing import Literal

from fastapi import APIRouter

from ..core.http import CtxDep
from ..delivery.domain.attempt import grace_cutoff
from ..explain.llm import LlmError
from ..identity.infrastructure.consents import has_consent
from ..shared.api.http import GuardedRoute, HttpError, IdentityDep, access
from ..shared.application.fields import Body
from ..shared.domain.text import storable
from ..shared.infrastructure.db import with_identity

router = APIRouter(route_class=GuardedRoute)

MAX_MESSAGES = 20
MAX_CHARS = 1000
CHAT_LIMIT = 20
SYSTEM = (
    "You are the IELTS study assistant of PANXG English, helping Vietnamese students. "
    "Answer briefly and clearly. Reply in the language of the student's last message "
    "(Vietnamese or English). Stay on English learning and IELTS."
)
STATUS = {"rate_limited": 429, "quota_exceeded": 429, "provider_error": 502, "bad_reply": 502}


class ChatMessage(Body):
    role: Literal["user", "assistant"]
    text: str


class ChatBody(Body):
    messages: list[ChatMessage]


def _valid(messages: list[ChatMessage]) -> bool:
    if not 1 <= len(messages) <= MAX_MESSAGES or messages[-1].role != "user":
        return False
    try:
        return all(0 < len(storable(m.text).strip()) and len(m.text) <= MAX_CHARS for m in messages)
    except ValueError:
        return False


@router.post("/api/chat")
@access(("student",), limit=CHAT_LIMIT, per="user")
def chat(body: ChatBody, ctx: CtxDep, identity: IdentityDep) -> dict[str, str]:
    if not _valid(body.messages):
        raise HttpError(422, "invalid_chat")
    with with_identity(ctx.pool, identity) as tx:
        if not has_consent(tx, "ai_processing"):
            raise HttpError(403, "ai_consent_required")
        # Same cutoff as openAttempts in app.attempt_result_row: an overdue attempt may not be settled yet.
        if tx.execute(
            """select 1 from attempts where student_id = app.user_id()
               and status = 'in_progress' and deadline_at >= %s limit 1""",
            (grace_cutoff(ctx.now()),),
        ).fetchone():
            raise HttpError(409, "exam_in_progress")
    if ctx.chat is None:
        raise HttpError(503, "chat_unavailable")
    try:
        reply = ctx.chat(SYSTEM, [{"role": m.role, "content": m.text} for m in body.messages])
    except LlmError as err:
        raise HttpError(STATUS[err.code], err.code) from None
    return {"reply": reply}
