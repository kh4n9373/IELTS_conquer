"""Delegated student permissions within a class."""

from typing import Literal

StudentPermissionCode = Literal[
    "files.manage",
    "chat.moderate",
    "chat.announce",
    "members.invite",
]

STUDENT_PERMISSIONS_ORDER: tuple[StudentPermissionCode, ...] = (
    "files.manage",
    "chat.moderate",
    "chat.announce",
    "members.invite",
)

StudentPermission: frozenset[str] = frozenset(STUDENT_PERMISSIONS_ORDER)


def normalize_permissions(raw: list[str]) -> list[str]:
    """Deduplicate and order valid permission codes canonically."""
    seen = set(raw)
    return [perm for perm in STUDENT_PERMISSIONS_ORDER if perm in seen]
