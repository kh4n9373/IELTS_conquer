"""Who is acting. Taken from the session, never from the request body."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

Role = Literal["student", "teacher", "admin"]


@dataclass(frozen=True)
class Identity:
    user_id: UUID
    role: Role
    teacher_id: UUID | None
