"""Event publishing contract from `api` use cases to the async `chat` service."""

from typing import Any, Protocol

CONTROL_CHANNEL = "panxg:chat:control"


class EventPublisher(Protocol):
    def publish(self, channel: str, payload: dict[str, Any]) -> None: ...


class NoopEventPublisher:
    def publish(self, channel: str, payload: dict[str, Any]) -> None:
        return
