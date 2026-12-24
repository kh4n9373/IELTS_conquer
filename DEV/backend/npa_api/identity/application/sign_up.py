"""First-time onboarding with a verified Google identity, held by a sign-up ticket."""

from dataclasses import dataclass

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ..domain.account import check_student
from ..domain.passwords import hash_password
from ..domain.tokens import hash_token, new_token
from .ports import BeginSystem, Profile
from .sign_in import Session, StartSession


def unusable_password_hash() -> str:
    """The account is Google-only until a password is set through the reset flow."""
    return hash_password(new_token())


@dataclass(frozen=True)
class SignUpTeacher:
    begin: BeginSystem
    now: Clock

    def __call__(self, ticket: str, profile: Profile, referral: str | None) -> None:
        """The teacher waits for an admin, so no session starts."""
        password_hash = unusable_password_hash()
        with self.begin() as accounts:
            accounts.sign_up_teacher(hash_token(ticket), password_hash, profile, referral, self.now())


@dataclass(frozen=True)
class StudentAnswers:
    invite_code: str | None
    age_group: str | None
    core_learning: bool
    ai_processing: bool


@dataclass(frozen=True)
class SignUpStudent:
    begin: BeginSystem
    now: Clock
    start_session: StartSession

    def __call__(
        self, ticket: str, profile: Profile, referral: str | None, answers: StudentAnswers
    ) -> Session:
        password_hash = unusable_password_hash()
        if answers.invite_code is None:
            raise DomainError("invite_required")
        check_student(age_group=answers.age_group, core_learning=answers.core_learning)
        try:
            with self.begin() as accounts:
                user_id = accounts.sign_up_student(
                    hash_token(ticket),
                    answers.invite_code,
                    password_hash,
                    profile,
                    referral,
                    answers.ai_processing,
                    self.now(),
                )
        except DomainError as err:
            # Name the bad invite code so the form can point at that field.
            if err.code == "invite_invalid":
                raise DomainError("signup_invite_invalid") from err
            raise
        return self.start_session(user_id)
