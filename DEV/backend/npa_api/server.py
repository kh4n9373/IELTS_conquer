import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI

from .app import build_app
from .delivery.infrastructure.sweep_thread import SweepThread
from .identity.application.ports import GoogleVerifier, Mailer
from .identity.infrastructure.google import TokenInfoVerifier
from .identity.infrastructure.mail import ConsoleMailer, MailThreads, smtp_from_env
from .shared.infrastructure.db import open_pool
from .shared.infrastructure.events import RedisEventPublisher
from .shared.infrastructure.logs import quiet_http_logs
from .shared.infrastructure.storage import create_store
from .tutoring.infrastructure.llm import MAX_CHATS, at_most, chat_from_env

log = logging.getLogger("npa.api")


def is_production() -> bool:
    """Any value but an empty one or `development`: a misspelled APP_ENV must not print password links."""
    return os.environ.get("APP_ENV", "") not in ("", "development")


def create_mailer() -> Mailer | None:
    """Without the SMTP settings production starts anyway: only mail is off. Half of them is an error."""
    if smtp := smtp_from_env():
        return smtp
    if not is_production():
        return ConsoleMailer()
    log.warning("No mail server is set up: password links are not sent")
    return None


def create_google() -> GoogleVerifier | None:
    """Optional: without GOOGLE_CLIENT_ID the Google button is hidden and its routes return 503."""
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    return TokenInfoVerifier(client_id) if client_id else None


def create_app() -> FastAPI:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required (connect as npa_app)")
    logging.basicConfig(level=logging.INFO)
    quiet_http_logs()
    mailer = create_mailer()
    pool = open_pool(database_url)
    # Optional: without GROQ_API_KEY and GEMINI_API_KEY both chat routes return 503.
    llm_client = httpx.Client(follow_redirects=False)
    chat = chat_from_env(llm_client)
    mails = MailThreads()
    events = RedisEventPublisher(os.environ.get("REDIS_URL"))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Started here, not in build_app, so tests that build the app never get a background thread.
        sweeper = SweepThread(app.state.attempts.settling.sweep)
        sweeper.start()
        try:
            yield
        finally:
            sweeper.stop()
            mails.stop()
            events.close()
            pool.close()
            llm_client.close()

    return build_app(
        pool=pool,
        mailer=mailer,
        later=mails.add,
        events=events,
        public_url=os.environ.get("PUBLIC_URL", "http://localhost:5173"),
        secure_cookies=is_production(),
        lifespan=lifespan,
        store=create_store(),
        google=create_google(),
        chat=at_most(chat, MAX_CHATS) if chat else None,
        # Off unless the AI gate has passed (BA/MVP_PLAN.md, section 7).
        review_chat=os.environ.get("AI_REVIEW_CHAT") == "1",
        explanations=os.environ.get("AI_EXPLANATIONS") == "1",  # the worker reads the same setting
        general_chat=os.environ.get("AI_CHAT") == "1",
    )


def main() -> None:
    production = is_production()
    uvicorn.run(
        "npa_api.server:create_app",
        factory=True,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "3000")),
        reload=os.environ.get("RELOAD") == "1",
        # Forwarded headers are trusted only from FORWARDED_ALLOW_IPS (default 127.0.0.1).
        proxy_headers=production,
        server_header=False,
    )
