"""Consent decisions in PostgreSQL, always the caller's own."""

from ...shared.infrastructure.db import Conn
from ..application.ports import Row
from ..domain.consent import TERMS_VERSION, ConsentPurpose


def has_consent(tx: Conn, purpose: ConsentPurpose) -> bool:
    """The latest decision wins. No record means no consent."""
    row = tx.execute(
        """select granted from consents where user_id = app.user_id() and purpose = %s
           order by created_at desc limit 1""",
        (purpose,),
    ).fetchone()
    return bool(row and row["granted"])


class PostgresConsents:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def history(self) -> list[Row]:
        return self.tx.execute(
            """select purpose, granted, terms_version as "termsVersion", created_at as "createdAt"
               from consents where user_id = app.user_id() order by created_at"""
        ).fetchall()

    def record(self, purpose: ConsentPurpose, granted: bool) -> None:
        self.tx.execute(
            "insert into consents (purpose, terms_version, granted) values (%s, %s, %s)",
            (purpose, TERMS_VERSION, granted),
        )
