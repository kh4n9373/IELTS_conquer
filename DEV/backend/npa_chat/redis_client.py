"""Async Redis protocol with a real redis.asyncio adapter and a deterministic in-memory fake for tests."""

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol


class ChatRedis(Protocol):
    async def ping(self) -> bool: ...
    async def set_ex(self, key: str, value: str, ttl_seconds: int) -> None: ...
    async def getdel(self, key: str) -> str | None: ...
    async def exists(self, key: str) -> bool: ...
    async def check_rate_limit(self, key: str, limit: int, window_seconds: int) -> bool: ...
    async def publish(self, channel: str, message: str) -> None: ...
    def subscribe(self, *channels: str) -> AsyncIterator[tuple[str, str]]: ...
    async def aclose(self) -> None: ...


class RealChatRedis:
    """Thin adapter around `redis.asyncio.Redis`."""

    def __init__(self, url: str) -> None:
        import redis.asyncio as aioredis

        self._client: Any = aioredis.from_url(
            url,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
            decode_responses=True,
        )

    async def ping(self) -> bool:
        try:
            return bool(await self._client.ping())
        except Exception:
            return False

    async def set_ex(self, key: str, value: str, ttl_seconds: int) -> None:
        await self._client.set(key, value, ex=ttl_seconds)

    async def getdel(self, key: str) -> str | None:
        value = await self._client.getdel(key)
        return str(value) if value is not None else None

    async def exists(self, key: str) -> bool:
        return bool(await self._client.exists(key))

    async def check_rate_limit(self, key: str, limit: int, window_seconds: int) -> bool:
        count = int(await self._client.incr(key))
        await self._client.expire(key, window_seconds, nx=True)
        return count <= limit

    async def publish(self, channel: str, message: str) -> None:
        await self._client.publish(channel, message)

    async def subscribe(self, *channels: str) -> AsyncIterator[tuple[str, str]]:
        pubsub = self._client.pubsub()
        await pubsub.subscribe(*channels)
        try:
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg and msg.get("type") == "message":
                    yield str(msg["channel"]), str(msg["data"])
                else:
                    await asyncio.sleep(0.01)
        finally:
            await pubsub.unsubscribe(*channels)
            await pubsub.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()


class InMemoryChatRedis:
    """Deterministic in-memory Redis + Pub/Sub fake for unit and integration tests."""

    def __init__(self, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._now = monotonic
        self._store: dict[str, tuple[str, float]] = {}
        self._rate: dict[str, tuple[int, float]] = {}
        self._subs: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[tuple[str, str]]]]] = {}
        self.healthy = True

    def _purge_if_expired(self, key: str) -> None:
        entry = self._store.get(key)
        if entry is not None and entry[1] <= self._now():
            del self._store[key]

    async def ping(self) -> bool:
        return self.healthy

    async def set_ex(self, key: str, value: str, ttl_seconds: int) -> None:
        self._store[key] = (value, self._now() + ttl_seconds)

    async def getdel(self, key: str) -> str | None:
        self._purge_if_expired(key)
        entry = self._store.pop(key, None)
        return entry[0] if entry is not None else None

    async def exists(self, key: str) -> bool:
        self._purge_if_expired(key)
        return key in self._store

    async def check_rate_limit(self, key: str, limit: int, window_seconds: int) -> bool:
        now = self._now()
        entry = self._rate.get(key)
        if entry is None or entry[1] <= now:
            self._rate[key] = (1, now + window_seconds)
            return 1 <= limit
        count = entry[0] + 1
        self._rate[key] = (count, entry[1])
        return count <= limit

    def publish_sync(self, channel: str, message: str) -> None:
        """Thread-safe publish for tests driving events from outside the ASGI event loop."""
        for loop, queue in list(self._subs.get(channel, ())):
            if not loop.is_closed():
                loop.call_soon_threadsafe(queue.put_nowait, (channel, message))

    async def publish(self, channel: str, message: str) -> None:
        self.publish_sync(channel, message)

    async def subscribe(self, *channels: str) -> AsyncIterator[tuple[str, str]]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        pair = (loop, queue)
        for ch in channels:
            self._subs.setdefault(ch, []).append(pair)
        try:
            while True:
                yield await queue.get()
        finally:
            for ch in channels:
                subs = self._subs.get(ch)
                if subs and pair in subs:
                    subs.remove(pair)

    async def aclose(self) -> None:
        return
