"""Best-effort Redis event publishing from `api` to `chat`.

Fault isolation: `api` must never fail or block exam/classroom requests if Redis is unset or down.
"""

import json
import logging
from contextlib import suppress
from typing import Any, Protocol

log = logging.getLogger("npa.events")

CONTROL_CHANNEL = "panxg:chat:control"


class EventPublisher(Protocol):
    def publish(self, channel: str, payload: dict[str, Any]) -> None: ...


class NoopEventPublisher:
    def publish(self, channel: str, payload: dict[str, Any]) -> None:
        return


class RedisEventPublisher:
    """Sync best-effort publisher using redis-py with short timeouts. Swallows all errors."""

    def __init__(self, redis_url: str | None) -> None:
        self._url = (redis_url or "").strip()
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            import redis

            self._client = redis.Redis.from_url(
                self._url,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
                decode_responses=True,
            )
        return self._client

    def publish(self, channel: str, payload: dict[str, Any]) -> None:
        if not self._url:
            return
        try:
            self._get_client().publish(channel, json.dumps(payload))
        except Exception as err:
            log.warning("Redis publish to %s skipped (%s)", channel, type(err).__name__)

    def close(self) -> None:
        if self._client is not None:
            with suppress(Exception):
                self._client.close()
            self._client = None
