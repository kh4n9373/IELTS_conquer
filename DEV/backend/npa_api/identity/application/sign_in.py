"""Sign in and out, and links that set a password. Nobody is signed in yet, so these are system
transactions. No connection is held while a password is hashed or Google or the mail server answers."""

import logging
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ..domain.account import check_google_sign_in
from ..domain.passwords import burn_password_check, hash_password, verify_password
from ..domain.tokens import hash_token, new_token
from .mail_limit import MailLimit
from .ports import Account, BeginSystem, GoogleError, GoogleIdentity, GoogleVerifier, Later, Mail, Mailer

log = logging.getLogger("npa.auth")

SESSION_TTL = timedelta(days=14)
RESET_TTL = timedelta(hours=1)
SIGNUP_TTL = timedelta(minutes=30)
# The link is the last line: the password link command prints only that.
LINK_TEXT = """Chào bạn,

Dùng liên kết ở cuối email này để đặt mật khẩu cho tài khoản PANXG English của bạn.

Liên kết dùng được một lần, trong {hours} giờ kể từ lúc gửi. Nhận nhiều email thì chỉ liên kết mới nhất dùng được. Ai có liên kết cũng đặt được mật khẩu, nên đừng chuyển tiếp email này.

Bạn không yêu cầu? Hãy bỏ qua email này, mật khẩu của bạn không đổi.

{link}"""  # noqa: E501


@dataclass(frozen=True)
class Session:
    user_id: UUID
    token: str


@dataclass(frozen=True)
class SignupTicket:
    """No account yet: holds the verified identity while the person fills in onboarding."""

    token: str
    email: str
    name: str
    picture: str | None


@dataclass(frozen=True)
class StartSession:
    begin: BeginSystem
    now: Clock

    def __call__(self, user_id: UUID) -> Session:
        token = new_token()
        with self.begin() as accounts:
            accounts.create_session(user_id, hash_token(token), self.now() + SESSION_TTL)
        return Session(user_id, token)


@dataclass(frozen=True)
class SignIn:
    begin: BeginSystem
    start_session: StartSession

    def __call__(self, email: str, password: str) -> Session:
        with self.begin() as accounts:
            account = accounts.find(email)
        if account is None:
            burn_password_check(password)
            raise DomainError("invalid_credentials")
        if not verify_password(password, account.password_hash) or account.status != "active":
            raise DomainError("invalid_credentials")
        return self.start_session(account.id)


@dataclass(frozen=True)
class SignInWithGoogle:
    begin: BeginSystem
    now: Clock
    google: GoogleVerifier | None  # None: Google sign-in is not set up
    start_session: StartSession

    def __call__(self, credential: str) -> Session | SignupTicket:
        person = self.verify(credential)
        with self.begin() as accounts:
            account = accounts.find(person.email)
        if account is None:
            return self.ticket(person)
        check_google_sign_in(account.status)
        with self.begin() as accounts:
            accounts.save_google_picture(account.id, person.picture)
        return self.start_session(account.id)

    def verify(self, credential: str) -> GoogleIdentity:
        if self.google is None:
            raise DomainError("google_unavailable")
        try:
            return self.google.verify(credential)
        except GoogleError as err:
            raise DomainError(str(err)) from err

    def ticket(self, person: GoogleIdentity) -> SignupTicket:
        token = new_token()
        name = person.name.strip()[:120] or person.email.split("@")[0][:120]
        with self.begin() as accounts:
            expires_at = self.now() + SIGNUP_TTL
            accounts.create_ticket(hash_token(token), person.email, name, person.picture, expires_at)
        return SignupTicket(token, person.email.strip().lower(), name, person.picture)


@dataclass(frozen=True)
class SignOut:
    begin: BeginSystem
    now: Clock

    def __call__(self, token: str) -> None:
        with self.begin() as accounts:
            accounts.revoke_session(hash_token(token), self.now())


@dataclass(frozen=True)
class SendPasswordLink:
    begin: BeginSystem
    now: Clock
    mailer: Mailer | None  # None: no mail provider is set up
    public_url: str

    def __call__(self, email: str, ttl: timedelta, subject: str) -> bool:
        """Waits for the mail server. False: no active account, or the mail could not be sent."""
        if self.mailer is None:  # before the lookup, so the answer is the same for every email
            raise DomainError("mail_unavailable")
        token = new_token()
        now = self.now()
        with self.begin() as accounts:
            address = accounts.create_reset(email, hash_token(token), now, now + ttl)
        if address is None:
            return False
        link = f"{self.public_url}/reset-password?token={token}"
        try:
            text = LINK_TEXT.format(hours=ttl // timedelta(hours=1), link=link)
            self.mailer.send(Mail(address, subject, text))
        except Exception:
            log.exception("Could not send password link")
            return False
        return True


@dataclass(frozen=True)
class ForgotPassword:
    """The answer does not tell whether the email has an account, neither in words nor in time: what
    differs, the limit, the new link and its mail, is left to `later`.

    No other mail goes out while the link of the last one works. So nobody can end that link or fill the
    inbox by asking again."""

    begin: BeginSystem
    send_password_link: SendPasswordLink
    later: Later  # raises `mail_unavailable` when too many run
    now: Clock
    limit: MailLimit

    def __call__(self, email: str) -> None:
        if self.send_password_link.mailer is None:
            raise DomainError("mail_unavailable")
        with self.begin() as accounts:
            account = accounts.find(email)  # here, so a database that is away is an error for every email
        self.later(lambda: self.mail_link(email, account))

    def mail_link(self, email: str, account: Account | None) -> None:
        if account is None or account.status != "active":
            return
        if not self.limit.take(account.id, self.now(), RESET_TTL):
            return
        sent = False
        try:
            sent = self.send_password_link(email, RESET_TTL, "Đặt lại mật khẩu")
        finally:
            if not sent:
                self.limit.failed(account.id, self.now())


@dataclass(frozen=True)
class ResetPassword:
    begin: BeginSystem
    now: Clock

    def __call__(self, token: str, password: str) -> None:
        password_hash = hash_password(password)
        with self.begin() as accounts:
            used = accounts.use_reset(hash_token(token), password_hash, self.now())
        if not used:
            raise DomainError("invalid_token")
