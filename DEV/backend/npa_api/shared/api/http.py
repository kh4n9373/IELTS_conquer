"""Request guard, HTTP errors and the table that maps business errors to them."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypeVar

from fastapi import Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.routing import APIRoute
from starlette.responses import Response

from ..domain.identity import Identity, Role

SESSION_COOKIE = "npa_session"

Access = Literal["public"] | tuple[Role, ...]
LimitPer = Literal["ip", "user"]
F = TypeVar("F", bound=Callable[..., Any])


class HttpError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


class RateLimiter:
    """Fixed-window, in-process counter. Enough for one API process in the pilot."""

    MAX_KEYS = 10_000

    def __init__(self, window_seconds: float = 60, clock: Callable[[], float] = time.monotonic) -> None:
        self.window = window_seconds
        self.clock = clock
        self.hits: dict[tuple[str, str], tuple[float, int]] = {}
        self.lock = threading.Lock()

    def allow(self, client: str, route: str, limit: int) -> bool:
        now = self.clock()
        key = (client, route)
        with self.lock:
            if len(self.hits) >= self.MAX_KEYS:
                self.hits = {k: v for k, v in self.hits.items() if now - v[0] < self.window}
            started, count = self.hits.get(key, (now, 0))
            if now - started >= self.window:
                started, count = now, 0
            self.hits[key] = (started, count + 1)
            return count < limit


@dataclass
class Guard:
    """What `GuardedRoute` needs from the app. Read on every request from `app.state.guard`."""

    limiter: RateLimiter | None
    # The live session of a cookie token. Must give its database connection back before it returns.
    identity_of: Callable[[str], Identity | None]


def access(rule: Access, limit: int | None = None, per: LimitPer = "ip") -> Callable[[F], F]:
    """Required on every endpoint. `limit` is requests per minute, counted per IP or per signed-in user."""

    def mark(endpoint: F) -> F:
        endpoint.__npa_access__ = rule  # type: ignore[attr-defined]
        endpoint.__npa_limit__ = limit  # type: ignore[attr-defined]
        endpoint.__npa_limit_per__ = per  # type: ignore[attr-defined]
        return endpoint

    return mark


def session_identity(request: Request) -> Identity | None:
    """Who the cookie belongs to. Asks the database, so never call it on the event loop."""
    guard: Guard = request.app.state.guard
    token = request.cookies.get(SESSION_COOKIE)
    return guard.identity_of(token) if token else None


def _authorize(request: Request, rule: Access) -> None:
    if rule == "public":
        return
    identity = session_identity(request)
    if identity is None:
        raise HttpError(401, "unauthenticated")
    if identity.role not in rule:
        raise HttpError(403, "forbidden")
    request.state.identity = identity


class GuardedRoute(APIRoute):
    """Deny by default: an endpoint without `@access` cannot be registered.

    The check runs before FastAPI parses the path or body, so an unauthorized caller
    learns nothing from validation errors.
    """

    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        rule = getattr(endpoint, "__npa_access__", None)
        if rule is None:
            raise RuntimeError(f"Route {path} must declare @access")
        self.access_rule: Access = rule
        self.rate_limit: int | None = getattr(endpoint, "__npa_limit__", None)
        self.limit_per: LimitPer = getattr(endpoint, "__npa_limit_per__", "ip")
        if self.limit_per == "user" and rule == "public":
            raise RuntimeError(f"Route {path} is public, so it cannot have a per-user limit")
        super().__init__(path, endpoint, **kwargs)

    def _check_limit(self, request: Request, client: str) -> None:
        guard: Guard = request.app.state.guard
        if guard.limiter is None or self.rate_limit is None:
            return
        if not guard.limiter.allow(client, self.path, self.rate_limit):
            raise HttpError(429, "rate_limited")

    def get_route_handler(self) -> Callable[[Request], Any]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            if self.limit_per == "ip":
                self._check_limit(request, request.client.host if request.client else "unknown")
            await run_in_threadpool(_authorize, request, self.access_rule)
            if self.limit_per == "user":
                self._check_limit(request, f"user:{request.state.identity.user_id}")
            response: Response = await handler(request)
            return response

        return guarded


def get_identity(request: Request) -> Identity:
    identity: Identity | None = getattr(request.state, "identity", None)
    if identity is None:
        raise HttpError(401, "unauthenticated")
    return identity


IdentityDep = Annotated[Identity, Depends(get_identity)]

# The one place that turns a DomainError code into an HTTP status and the code the client sees.
DOMAIN_ERRORS: dict[str, tuple[int, str]] = {
    "invite_invalid": (404, "not_found"),
    "email_taken": (409, "email_taken"),
    "other_teacher": (409, "other_teacher"),
    "not_found": (404, "not_found"),
    "forbidden": (403, "forbidden"),
    "teacher_not_found": (404, "not_found"),
    "not_a_teacher": (400, "not_a_teacher"),
    "teacher_inactive": (400, "teacher_inactive"),
    "already_class_teacher": (400, "already_class_teacher"),
    "cannot_remove_owner": (400, "cannot_remove_owner"),
    "not_open": (409, "not_open"),
    "closed": (409, "not_open"),
    "no_attempts_left": (409, "no_attempts_left"),
    "removed_from_class": (403, "removed_from_class"),
    "test_archived": (409, "test_archived"),
    "attempt_closed": (409, "attempt_closed"),
    "invalid_items": (400, "invalid_input"),
    "ticket_invalid": (400, "ticket_invalid"),
    "invalid_input": (400, "invalid_input"),
    "class_archived": (409, "class_archived"),
    "test_not_published": (409, "test_not_published"),
    "no_students": (400, "no_students"),
    "invalid_student": (400, "invalid_student"),
    "invalid_release": (409, "invalid_release"),
    "assignment_cancelled": (409, "assignment_cancelled"),
    "assignment_started": (409, "assignment_started"),
    "stale_device": (409, "stale_device"),
    "storage_unavailable": (503, "storage_unavailable"),
    "attempt_not_final": (409, "attempt_not_final"),
    "question_correct": (409, "question_correct"),
    "test_locked": (409, "test_locked"),
    "file_too_large": (413, "file_too_large"),
    # What is inside the file. A wrong Content-Type is also `not_pdf`, but 415 from the route.
    "not_pdf": (422, "not_pdf"),
    "encrypted_pdf": (422, "encrypted_pdf"),
    "corrupt_pdf": (422, "corrupt_pdf"),
    "too_many_pages": (422, "too_many_pages"),
    "corrupt_image": (422, "corrupt_image"),
    "corrupt_docx": (422, "corrupt_docx"),
    "docx_too_large": (422, "docx_too_large"),
    "key_no_answers": (422, "key_no_answers"),
    "key_source_changed": (409, "key_source_changed"),
    "key_source_missing": (409, "key_source_missing"),
    "key_no_text_layer": (409, "key_no_text_layer"),
    "key_has_text_layer": (409, "key_has_text_layer"),
    "ocr_in_progress": (409, "ocr_in_progress"),
    "key_changed": (409, "key_changed"),
    "question_gone": (409, "question_gone"),
    "key_unchanged": (409, "key_unchanged"),
    "answer_not_option": (409, "answer_not_option"),
    "ocr_not_retryable": (409, "ocr_not_retryable"),
    "import_invalid": (400, "import_invalid"),
    "not_manual": (409, "not_manual"),
    "too_many_questions": (409, "too_many_questions"),
    "invalid_credentials": (401, "invalid_credentials"),
    "invalid_google_token": (401, "invalid_google_token"),
    "google_unavailable": (503, "google_unavailable"),
    "mail_unavailable": (503, "mail_unavailable"),
    "teacher_pending": (403, "teacher_pending"),
    "invalid_token": (400, "invalid_token"),
    "invite_required": (400, "invite_required"),
    "age_restricted": (403, "age_restricted"),
    "consent_required": (400, "consent_required"),
    # A bad invite code while onboarding, where the form points at that field. Elsewhere: `invite_invalid`.
    "signup_invite_invalid": (404, "invite_invalid"),
    "setup_incomplete": (400, "setup_incomplete"),
    "not_pending": (409, "not_pending"),
    "invalid_chat": (422, "invalid_chat"),
    "ai_consent_required": (403, "ai_consent_required"),
    "exam_in_progress": (409, "exam_in_progress"),
    "exam_locked": (403, "exam_locked"),
    "system_folder_readonly": (403, "system_folder_readonly"),
    "folder_depth_exceeded": (422, "folder_depth_exceeded"),
    "unsupported_file_type": (415, "unsupported_file_type"),
    "class_quota_exceeded": (413, "class_quota_exceeded"),
    "chat_unavailable": (503, "chat_unavailable"),
    "review_chat_off": (503, "review_chat_off"),
    "result_not_released": (409, "result_not_released"),
    "reply_withheld": (502, "reply_withheld"),
    # Why the AI provider did not answer the chat.
    "rate_limited": (429, "rate_limited"),
    "quota_exceeded": (429, "quota_exceeded"),
    "provider_error": (502, "provider_error"),
    "bad_reply": (502, "bad_reply"),
}
