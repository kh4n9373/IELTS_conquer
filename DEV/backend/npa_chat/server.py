"""Entrypoint for the dedicated async `chat` container (`npa-chat`)."""

import logging
import os

import uvicorn
from fastapi import FastAPI

from npa_api.server import is_production
from npa_api.shared.infrastructure.logs import quiet_http_logs
from npa_api.shared.infrastructure.storage import create_store

from .ai import class_ai_streamer_from_env
from .app import build_chat_app
from .db import open_async_pool
from .redis_client import RealChatRedis


def create_chat_app() -> FastAPI:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required (connect as npa_app)")
    redis_url = os.environ.get("REDIS_URL", "redis://redis:6379/0")
    public_url = os.environ.get("PUBLIC_URL", "http://localhost:5173")
    logging.basicConfig(level=logging.INFO)
    quiet_http_logs()
    pool = open_async_pool(database_url, open_immediately=False)
    redis = RealChatRedis(redis_url)
    store = create_store()
    ai_streamer = class_ai_streamer_from_env()
    return build_chat_app(
        pool=pool,
        redis=redis,
        public_url=public_url,
        store=store,
        ai_streamer=ai_streamer,
    )


def main() -> None:
    production = is_production()
    uvicorn.run(
        "npa_chat.server:create_chat_app",
        factory=True,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "3001")),
        reload=os.environ.get("RELOAD") == "1",
        proxy_headers=production,
        server_header=False,
    )
