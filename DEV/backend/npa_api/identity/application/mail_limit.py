"""How many password mails "forgot password" may cause."""

import logging
import secrets
import threading
from datetime import UTC, datetime, timedelta
from uuid import UUID

log = logging.getLogger("npa.auth")

# At most 200 mails in any 24 hours. Gmail allows about 500: the rest is for the teachers an admin adds.
WINDOW = timedelta(hours=6)
FEWEST, MOST = 25, 40
RETRY = timedelta(minutes=5)


class MailLimit:
    """Counts only mails, so asking for emails without an account uses up nothing.

    How many a window allows is drawn anew each time. With a fixed number, someone could use up all but
    one, ask for another email and see from their own mail whether that one was taken.

    shortcut: kept in memory, so each restart allows up to MOST more mails and one more for an account.
    Keep it in the database if the server ever restarts more than about six times a day."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ends = datetime.min.replace(tzinfo=UTC)
        self.left = 0
        self.again_at: dict[UUID, datetime] = {}  # only accounts that were just mailed, so it stays small

    def take(self, account_id: UUID, now: datetime, wait: timedelta) -> bool:
        with self.lock:
            if now >= self.ends:
                self.ends = now + WINDOW
                self.left = FEWEST + secrets.randbelow(MOST - FEWEST + 1)
            self.again_at = {key: at for key, at in self.again_at.items() if at > now}
            if account_id in self.again_at or not self.left:
                return False
            self.again_at[account_id] = now + wait
            self.left -= 1
            if not self.left:
                until = self.ends.strftime("%Y-%m-%d %H:%M UTC")
                log.warning("No more password links until %s: too many were asked for", until)
            return True

    def failed(self, account_id: UUID, now: datetime) -> None:
        """No link arrived, so the person need not wait as long. The mail stays counted: a mail server
        that is in trouble must not get a login for every request."""
        with self.lock:
            self.again_at[account_id] = now + RETRY
