"""The code a student types to enter a class."""

import secrets

# No 0/O or 1/I, so codes survive being read aloud in class.
INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_invite_code(length: int = 8) -> str:
    return "".join(secrets.choice(INVITE_ALPHABET) for _ in range(length))
