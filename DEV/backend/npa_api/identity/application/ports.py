"""What the use cases need from outside. `bootstrap.py` supplies the real thing."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from ...shared.application.audit import Audit
from ...shared.domain.identity import Identity
from ..domain.consent import ConsentPurpose
from ..domain.setup import Setup

Row = dict[str, Any]


class GoogleError(Exception):
    """`unavailable` means Google could not be reached; otherwise the token itself was refused."""

    def __init__(self, unavailable: bool = False) -> None:
        super().__init__("google_unavailable" if unavailable else "invalid_google_token")
        self.unavailable = unavailable


@dataclass(frozen=True)
class GoogleIdentity:
    email: str
    name: str
    picture: str | None = None


class GoogleVerifier(Protocol):
    client_id: str

    def verify(self, credential: str) -> GoogleIdentity: ...


@dataclass(frozen=True)
class Mail:
    to: str
    subject: str
    text: str


class Mailer(Protocol):
    def send(self, mail: Mail) -> None: ...


Later = Callable[[Callable[[], object]], object]  # runs a job after the answer, or refuses it


@dataclass(frozen=True)
class Account:
    id: UUID
    password_hash: str
    status: str


@dataclass(frozen=True)
class Profile:
    display_name: str
    phone: str | None
    current_band: float | None
    target_band: float | None


class Accounts(Protocol):
    """One system transaction: nobody is signed in yet. Takes the hash of a token, never the token."""

    def find(self, email: str) -> Account | None: ...

    def create_session(self, user_id: UUID, token_hash: str, expires_at: datetime) -> None: ...

    def revoke_session(self, token_hash: str, now: datetime) -> None: ...

    def create_reset(self, email: str, token_hash: str, now: datetime, expires_at: datetime) -> str | None:
        """Ends the earlier links. Returns the address to write to, None without an active account."""
        ...

    def use_reset(self, token_hash: str, password_hash: str, now: datetime) -> bool:
        """Sets the password and ends every session. False when the link is used, expired or unknown."""
        ...

    def save_google_picture(self, user_id: UUID, picture: str | None) -> None: ...

    def create_ticket(
        self, token_hash: str, email: str, name: str, picture: str | None, expires_at: datetime
    ) -> None: ...

    def sign_up_teacher(
        self, ticket_hash: str, password_hash: str, profile: Profile, referral: str | None, now: datetime
    ) -> None: ...

    def sign_up_student(
        self,
        ticket_hash: str,
        invite_code: str,
        password_hash: str,
        profile: Profile,
        referral: str | None,
        ai_consent: bool,
        now: datetime,
    ) -> UUID: ...


BeginSystem = Callable[[], AbstractContextManager[Accounts]]


class Profiles(Protocol):
    """The caller's own profile."""

    def me(self) -> Row | None: ...

    def update(self, profile: Profile) -> None: ...

    def complete_setup(self, setup: Setup, now: datetime) -> None: ...

    def save_photo(self, jpeg: bytes, now: datetime) -> None: ...

    def photo(self) -> bytes | None: ...


class Consents(Protocol):
    """The caller's own decisions. They are added, never changed."""

    def history(self) -> list[Row]:
        """Oldest first."""
        ...

    def record(self, purpose: ConsentPurpose, granted: bool) -> None: ...


class Teachers(Protocol):
    def all(self) -> list[Row]: ...

    def create(self, email: str, password_hash: str, display_name: str) -> UUID: ...

    def lock_status(self, teacher_id: UUID) -> str | None:
        """Holds the account, so two admins cannot change it at once. None when it is no teacher."""
        ...

    def set_status(self, teacher_id: UUID, status: str) -> None: ...


@dataclass(frozen=True)
class Work:
    """One transaction under the caller's identity."""

    profiles: Profiles
    consents: Consents
    teachers: Teachers
    audit: Audit


Begin = Callable[[Identity], AbstractContextManager[Work]]
