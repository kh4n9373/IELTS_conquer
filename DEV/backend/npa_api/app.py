import asyncio
import logging
import re
from contextlib import suppress
from datetime import UTC, datetime
from functools import partial
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .authoring.api import answer_keys, exam_import, files, tests
from .bootstrap import (
    assignment_use_cases,
    attempt_use_cases,
    chat_use_cases,
    class_file_use_cases,
    classroom_use_cases,
    file_use_cases,
    identity_use_cases,
    import_questions,
    key_use_cases,
    review_use_cases,
    session_lookup,
    test_use_cases,
)
from .classroom.api import classes, invites
from .classroom.api import files as class_files
from .delivery.api import assignments as delivery_assignments
from .delivery.api import attempts as delivery_attempts
from .identity.api import admin, auth, consent, profile
from .identity.application.ports import GoogleVerifier, Later, Mailer
from .review.api import review
from .shared.api import health
from .shared.api.http import (
    DOMAIN_ERRORS,
    Access,
    Guard,
    GuardedRoute,
    HttpError,
    RateLimiter,
    session_identity,
)
from .shared.application.files import FileStore
from .shared.domain.clock import Clock
from .shared.domain.errors import DomainError
from .shared.infrastructure.db import Pool, is_ready
from .shared.infrastructure.events import EventPublisher, NoopEventPublisher
from .tutoring.api import chat as tutoring_chat
from .tutoring.application.ports import Chat

log = logging.getLogger("npa.api")
# What anyone may send. More needs a session, on the paths below.
BODY_LIMIT = 64 * 1024
# How much of a refused body is still read, and for how long.
DISCARD_LIMIT = 30 * 1024 * 1024
DISCARD_SECONDS = 30
# Only these exact paths take a large raw file; the handler enforces its own limit. Their guard refuses
# a caller without a session before any of the body is read.
UPLOAD_PATH = re.compile(
    r"/api/(me/photo|tests/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/(pdf|key-source))"
)
CLASS_FILE_UPLOAD_PATH = re.compile(
    r"/api/classes/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/files"
)

# Imported exam JSON (1 MB of text, escaped inside a JSON string) and its step-2 edits.
IMPORT_LIMIT = 3 * 1024 * 1024
IMPORT_PATH = re.compile(
    r"/api/tests/(import/validate|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/import)"
)

# The page sends the whole test or the whole key each time. 10 passages of 50,000 characters and 40 questions,
# each with a prompt of 2,000, 26 options and 20 answers of 300, at 4 bytes a character, make 4.5 MB.
TEST_LIMIT = 5 * 1024 * 1024
TEST_PATH = re.compile(
    r"/api/tests/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/(structure|key/(items|review|corrections))"
)


def body_limit(path: str) -> int:
    if TEST_PATH.fullmatch(path):
        return TEST_LIMIT
    return IMPORT_LIMIT if IMPORT_PATH.fullmatch(path) else BODY_LIMIT


async def discard(receive: Receive) -> None:
    """Reads the rest of a body and keeps none of it. A caller that asked to close the connection, as the
    Vite dev proxy does, loses the answer when the server closes with part of the body unread."""
    with suppress(TimeoutError):
        async with asyncio.timeout(DISCARD_SECONDS):
            while (await receive()).get("more_body"):
                pass


class BodyLimit:
    """Rejects oversized requests before any handler buffers them."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["method"] == "PUT" and UPLOAD_PATH.fullmatch(scope["path"]):
            await self.app(scope, receive, send)
            return
        if scope["method"] == "POST" and CLASS_FILE_UPLOAD_PATH.fullmatch(scope["path"]):
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        length = request.headers.get("content-length", "")
        declared = int(length) if length.isdecimal() else 0
        most, allowed = body_limit(scope["path"]), BODY_LIMIT
        body = bytearray()
        message: Message = {"type": "http.request", "more_body": True}
        while True:
            size = max(declared, len(body))
            if allowed < size <= most:
                # A cookie alone proves nothing, so the session is looked up.
                if (await run_in_threadpool(session_identity, request)) is not None:
                    allowed = most
            if size > allowed:
                if allowed < declared <= DISCARD_LIMIT:
                    await discard(receive)
                refusal = _error(413, "too_large") if size > most else _error(401, "unauthenticated")
                await refusal(scope, receive, send)
                return
            if not message.get("more_body"):
                break
            message = await receive()
            body += message.get("body", b"")
        # One message: a body in tiny pieces would cost far more than its bytes if each piece were kept.
        whole: Message = {"type": "http.request", "body": bytes(body), "more_body": False}
        body.clear()
        messages = [whole]
        if message["type"] != "http.request":  # the caller went away
            whole["more_body"] = True
            messages.append(message)

        async def replay() -> Message:
            return messages.pop(0) if messages else await receive()

        await self.app(scope, replay, send)


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def build_app(
    *,
    pool: Pool,
    mailer: Mailer | None,
    public_url: str,
    secure_cookies: bool,
    now: Clock | None = None,
    rate_limit: bool = True,
    lifespan: Any = None,
    store: FileStore | None = None,
    google: GoogleVerifier | None = None,
    chat: Chat | None = None,
    review_chat: bool = False,
    explanations: bool = False,
    general_chat: bool = False,
    later: Later = lambda job: job(),  # at once; `server.py` has a thread for it
    events: EventPublisher | None = None,
) -> FastAPI:
    # Docs routes are off: they would be endpoints without an access rule.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    now = now or (lambda: datetime.now(UTC))
    publisher: EventPublisher = events if events is not None else NoopEventPublisher()
    app.state.database_ready = partial(is_ready, pool)
    app.state.guard = Guard(RateLimiter() if rate_limit else None, session_lookup(pool, now))
    identity = identity_use_cases(pool, now, mailer, google, public_url, secure_cookies, later)
    app.state.auth = identity.auth
    app.state.profile = identity.profile
    app.state.consent = identity.consent
    app.state.teachers = identity.teachers
    app.state.classes, app.state.invites = classroom_use_cases(pool, now, publisher)
    app.state.class_files = class_file_use_cases(pool, now, store)
    app.state.tests = test_use_cases(pool, now)
    app.state.files = file_use_cases(pool, now, store)
    app.state.answer_keys = key_use_cases(pool, now, store, explanations)
    app.state.import_questions = import_questions(pool)
    app.state.assignments = assignment_use_cases(pool, now, explanations)
    attempts = attempt_use_cases(pool, now, store, publisher)
    app.state.attempts = attempts
    app.state.review = review_use_cases(pool, now, attempts.settling, explanations)
    app.state.chat, app.state.review_chat = chat_use_cases(
        pool, now, chat, app.state.review.queries.review, review_chat, general_chat
    )
    app.add_middleware(BodyLimit)

    @app.exception_handler(HttpError)
    async def on_http_error(_: Request, err: HttpError) -> JSONResponse:
        return _error(err.status, err.code)

    @app.exception_handler(DomainError)
    async def on_domain_error(_: Request, err: DomainError) -> JSONResponse:
        known = DOMAIN_ERRORS.get(err.code)
        if known is None:
            raise err  # an internal fault: logged and answered as 500 below
        return _error(*known)

    @app.exception_handler(RequestValidationError)
    async def on_invalid(_: Request, __: RequestValidationError) -> JSONResponse:
        return _error(400, "invalid_input")

    @app.exception_handler(HTTPException)
    async def on_framework_error(_: Request, err: HTTPException) -> JSONResponse:
        return _error(err.status_code, "not_found" if err.status_code == 404 else "bad_request")

    @app.exception_handler(Exception)
    async def on_crash(_: Request, err: Exception) -> JSONResponse:
        log.error("Unhandled error", exc_info=err)
        return _error(500, "internal_error")

    # Added route by route: include_router wraps them, which would hide them from the guard check.
    for module in (
        health,
        auth,
        profile,
        admin,
        classes,
        class_files,
        invites,
        consent,
        tests,
        exam_import,
        answer_keys,
        files,
        delivery_assignments,
        delivery_attempts,
        review,
        tutoring_chat,
    ):
        app.router.routes.extend(module.router.routes)

    assert_all_guarded(app)
    return app


def assert_all_guarded(app: FastAPI) -> None:
    """Deny by default, including routes added outside the guarded routers."""
    for route in app.routes:
        if not isinstance(route, GuardedRoute):
            raise RuntimeError(f"Route {getattr(route, 'path', route)} must declare @access")


def access_table(app: FastAPI) -> list[tuple[str, str, Access]]:
    """Every registered route and its access rule. The tenant matrix test reads this."""
    return [
        (method, route.path, route.access_rule)
        for route in app.routes
        if isinstance(route, GuardedRoute)
        for method in sorted(route.methods or ())
        if method != "HEAD"
    ]
