import logging
import os
import queue
import re
import smtplib
import ssl
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import localtime, make_msgid

from ...shared.domain.errors import DomainError
from ...shared.domain.text import normalize_email
from ..application.ports import Mail

log = logging.getLogger("npa.mail")
# shortcut: each step has this long, not the whole mail. Needs a total if a server ever answers in drips.
STEP_SECONDS = 10
MAX_WAITING = 100  # at one or two seconds a mail, the last one is sent within a few minutes


class ConsoleMailer:
    """Development only: it writes the whole mail, with its link, to the log."""

    def send(self, mail: Mail) -> None:
        log.warning("[mail] to=%s subject=%s\n%s", mail.to, mail.subject, mail.text)


@dataclass(frozen=True)
class SmtpMailer:
    """Raises when the server did not take the mail. Its errors quote addresses: never log their text."""

    host: str
    port: int
    user: str  # also the sender
    password: str = field(repr=False)
    implicit_tls: bool

    def send(self, mail: Mail) -> None:
        domain = self.user.split("@")[1]
        message = EmailMessage()  # refuses a line break in a header
        message["From"] = Address("PANXG English", addr_spec=self.user)
        message["To"] = mail.to
        message["Subject"] = mail.subject
        message["Date"] = localtime()
        message["Message-ID"] = make_msgid(domain=domain)
        message.set_content(mail.text, cte="quoted-printable")
        smtp = self._connect()
        try:
            smtp.login(self.user, self.password)
            smtp.send_message(message, self.user, [mail.to])
            with suppress(OSError):  # the mail is taken, whatever comes after
                smtp.quit()
        finally:
            smtp.close()

    def _connect(self) -> smtplib.SMTP:
        context = ssl.create_default_context()  # checks the certificate and the name in it
        # Named, or smtplib asks DNS for the name of this machine, which has no time limit.
        me = "localhost"
        if self.implicit_tls:
            return smtplib.SMTP_SSL(self.host, self.port, me, timeout=STEP_SECONDS, context=context)
        smtp = smtplib.SMTP(self.host, self.port, me, timeout=STEP_SECONDS)
        try:
            smtp.starttls(context=context)  # raises when the server does not offer it
        except BaseException:
            smtp.close()
            raise
        return smtp


def smtp_from_env() -> SmtpMailer | None:
    """All four settings or none. The errors name a setting and never its value."""
    names = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD")
    host, port, user, password = values = [os.environ.get(name, "").strip() for name in names]
    if not any(values):
        return None
    missing = [name for name, value in zip(names, values, strict=True) if not value]
    if missing:
        raise RuntimeError(f"Mail settings missing: {', '.join(missing)}. Set all four or none")
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise RuntimeError("SMTP_HOST must be only a name, such as smtp.gmail.com")
    if port not in ("465", "587"):
        raise RuntimeError("SMTP_PORT must be 465 (TLS) or 587 (STARTTLS)")
    try:
        user = normalize_email(user)
    except ValueError:
        raise RuntimeError("SMTP_USER must be an email address") from None
    if host.lower() == "smtp.gmail.com":
        password = "".join(password.split())  # Google shows an app password in four groups
    if not password.isascii():
        raise RuntimeError("SMTP_PASSWORD has a character that cannot be sent")
    return SmtpMailer(host, int(port), user, password, implicit_tls=port == "465")


class MailThread(threading.Thread):
    """Sends password links one after the other, so no request waits for the mail server."""

    def __init__(self, waiting: int = MAX_WAITING) -> None:
        super().__init__(name="mail", daemon=True)
        self.jobs: queue.Queue[Callable[[], object]] = queue.Queue(waiting)

    def add(self, job: Callable[[], object]) -> None:
        try:
            self.jobs.put_nowait(job)
        except queue.Full:
            log.error("Too many password links are waiting: new ones are refused")
            raise DomainError("mail_unavailable") from None

    def run(self) -> None:
        while True:
            job = self.jobs.get()
            try:
                job()
            except Exception:
                log.exception("Could not send password link")
            finally:
                self.jobs.task_done()

    def stop(self, seconds: float = 5) -> None:
        """Lets the waiting mails go out, but not for long: Docker kills the process after 10 seconds."""
        deadline = time.monotonic() + seconds
        while self.jobs.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.05)
        if left := self.jobs.unfinished_tasks:
            log.warning("Stopped before %d password links were sent", left)
