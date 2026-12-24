import logging

from ..application.ports import Mail

log = logging.getLogger("npa.mail")


class ConsoleMailer:
    """Development mailer. A real provider is chosen with the hosting decision (BA question 1)."""

    def send(self, mail: Mail) -> None:
        log.warning("[mail] to=%s subject=%s\n%s", mail.to, mail.subject, mail.text)
