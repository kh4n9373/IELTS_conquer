"""Who may have an account, sign in or be approved."""

from ...shared.domain.errors import DomainError


def check_student(*, age_group: str | None, core_learning: bool) -> None:
    if age_group != "18_plus":
        raise DomainError("age_restricted")
    if not core_learning:
        raise DomainError("consent_required")


def check_google_sign_in(status: str) -> None:
    if status == "pending":
        raise DomainError("teacher_pending")
    if status != "active":
        raise DomainError("invalid_credentials")


def check_pending(status: str) -> None:
    if status != "pending":
        raise DomainError("not_pending")
