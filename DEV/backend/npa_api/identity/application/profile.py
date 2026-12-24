"""The signed-in user's own profile."""

from dataclasses import dataclass

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.setup import Setup
from .ports import Begin, Profile, Row


@dataclass(frozen=True)
class ProfileQueries:
    begin: Begin

    def me(self, identity: Identity) -> Row | None:
        with self.begin(identity) as work:
            return work.profiles.me()

    def photo(self, identity: Identity) -> bytes:
        with self.begin(identity) as work:
            jpeg = work.profiles.photo()
        if jpeg is None:
            raise DomainError("not_found")
        return jpeg


@dataclass(frozen=True)
class UpdateProfile:
    begin: Begin

    def __call__(self, identity: Identity, profile: Profile) -> Row | None:
        with self.begin(identity) as work:
            work.profiles.update(profile)
            return work.profiles.me()


@dataclass(frozen=True)
class CompleteSetup:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, setup: Setup) -> Row | None:
        answers = setup.answers_of(identity.role)
        with self.begin(identity) as work:
            work.profiles.complete_setup(answers, self.now())
            return work.profiles.me()


@dataclass(frozen=True)
class SavePhoto:
    begin: Begin
    now: Clock

    def __call__(self, identity: Identity, jpeg: bytes) -> None:
        with self.begin(identity) as work:
            work.profiles.save_photo(jpeg, self.now())
