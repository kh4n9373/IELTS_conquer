"""Accounts before sign-in, in PostgreSQL, through functions that only the system connection may call."""

from datetime import datetime
from uuid import UUID

from ...shared.infrastructure.db import Conn, domain_errors
from ..application.ports import Account, Profile
from ..domain.consent import TERMS_VERSION


class PostgresAccounts:
    """`domain_errors` only where the function raises errors for the client: any other stays a 500."""

    def __init__(self, conn: Conn) -> None:
        self.conn = conn

    def find(self, email: str) -> Account | None:
        row = self.conn.execute("select * from app.login_lookup(%s)", (email,)).fetchone()
        return Account(row["id"], row["password_hash"], row["status"]) if row else None

    def create_session(self, user_id: UUID, token_hash: str, expires_at: datetime) -> None:
        self.conn.execute("select app.session_create(%s, %s, %s)", (user_id, token_hash, expires_at))

    def revoke_session(self, token_hash: str, now: datetime) -> None:
        self.conn.execute("select app.session_revoke(%s, %s)", (token_hash, now))

    def create_reset(self, email: str, token_hash: str, now: datetime, expires_at: datetime) -> str | None:
        row = self.conn.execute(
            "select email from app.reset_create(%s, %s, %s, %s)", (email, token_hash, now, expires_at)
        ).fetchone()
        return row["email"] if row else None

    def use_reset(self, token_hash: str, password_hash: str, now: datetime) -> bool:
        row = self.conn.execute(
            "select app.reset_consume(%s, %s, %s) as ok", (token_hash, password_hash, now)
        ).fetchone()
        return bool(row and row["ok"])

    def save_google_picture(self, user_id: UUID, picture: str | None) -> None:
        self.conn.execute("select app.google_touch(%s, %s)", (user_id, picture))

    def create_ticket(
        self, token_hash: str, email: str, name: str, picture: str | None, expires_at: datetime
    ) -> None:
        self.conn.execute(
            "select app.signup_ticket_create(%s, %s, %s, %s, %s)",
            (token_hash, email, name, picture, expires_at),
        )

    def sign_up_teacher(
        self, ticket_hash: str, password_hash: str, profile: Profile, referral: str | None, now: datetime
    ) -> None:
        with domain_errors():
            self.conn.execute(
                "select app.onboard_teacher(%s, %s, %s, %s, %s, %s)",
                (ticket_hash, password_hash, profile.display_name, profile.phone, referral, now),
            )

    def sign_up_student(
        self,
        ticket_hash: str,
        invite_code: str,
        password_hash: str,
        profile: Profile,
        referral: str | None,
        ai_consent: bool,
        now: datetime,
    ) -> UUID:
        with domain_errors():
            [row] = self.conn.execute(
                """select app.onboard_student(
                     %s, %s, %s, %s, %s, %s, %s::numeric, %s::numeric, %s, %s, %s) as id""",
                (
                    ticket_hash,
                    invite_code,
                    password_hash,
                    profile.display_name,
                    profile.phone,
                    referral,
                    profile.current_band,
                    profile.target_band,
                    ai_consent,
                    TERMS_VERSION,
                    now,
                ),
            ).fetchall()
        user_id: UUID = row["id"]
        return user_id
