"""The audit log, as the use cases see it."""

from typing import Any, Protocol
from uuid import UUID


class Audit(Protocol):
    def __call__(
        self, *, action: str, entity: str, entity_id: UUID | str, before: Any = None, after: Any = None
    ) -> None: ...
