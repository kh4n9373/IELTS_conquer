"""The rules of a test (Đề). Pure: no database, no HTTP."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from ...shared.domain.errors import DomainError

SourceType = Literal["self_authored", "licensed", "commercial", "other"]
TestType = Literal["ielts_standard", "course"]
Authoring = Literal["pdf", "manual"]
Status = Literal["draft", "published", "archived"]


@dataclass(frozen=True)
class Test:
    id: UUID
    teacher_id: UUID
    authoring: Authoring
    status: Status

    def require_draft(self) -> None:
        if self.status != "draft":
            raise DomainError("test_locked")

    def require_not_archived(self) -> None:
        if self.status == "archived":
            raise DomainError("test_locked")

    def require_manual(self) -> None:
        if self.authoring != "manual":
            raise DomainError("not_manual")

    def require_correctable(self) -> None:
        """A draft's key is typed, not corrected. An archived test can still be corrected."""
        if self.status == "draft":
            raise DomainError("test_not_published")

    def require_published(self) -> None:
        if self.status != "published":
            raise DomainError("test_not_published")
