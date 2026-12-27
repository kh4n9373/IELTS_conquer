import logging

from ..application.ports import Mail

log = logging.getLogger("npa.mail")


class ConsoleMailer:
    """Development only: it writes the whole mail, with its link, to the log."""

    def send(self, mail: Mail) -> None:
        log.warning("[mail] to=%s subject=%s\n%s", mail.to, mail.subject, mail.text)
