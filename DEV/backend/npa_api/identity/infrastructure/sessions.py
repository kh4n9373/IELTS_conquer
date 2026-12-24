"""Who a session token belongs to."""

from datetime import datetime

from ...shared.domain.identity import Identity
from ...shared.infrastructure.db import Conn
from ..domain.tokens import hash_token


def session_identity(conn: Conn, token: str, now: datetime) -> Identity | None:
    """None when the session is unknown, expired or revoked, or its user is not active."""
    row = conn.execute("select * from app.session_identity(%s, %s)", (hash_token(token), now)).fetchone()
    return Identity(row["user_id"], row["role"], row["teacher_id"]) if row else None
