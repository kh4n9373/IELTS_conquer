"""The caller's own profile in PostgreSQL. Changes go through functions that touch only the caller's row."""

from datetime import datetime

from ...shared.domain.identity import Identity
from ...shared.infrastructure.db import Conn
from ..application.ports import Profile, Row
from ..domain.setup import Setup


class PostgresProfiles:
    def __init__(self, tx: Conn, identity: Identity) -> None:
        self.tx = tx
        self.user_id = identity.user_id

    def me(self) -> Row | None:
        # The uploaded photo wins over the Google picture; the query string busts the browser cache.
        return self.tx.execute(
            """select id, email, display_name as "displayName", role,
                 case when photo_updated_at is not null
                   then '/api/me/photo?v=' || (extract(epoch from photo_updated_at) * 1000)::bigint
                   else avatar_url end as "avatarUrl",
                 phone, referral_source as "referralSource", current_band::float as "currentBand",
                 target_band::float as "targetBand", created_at as "createdAt",
                 case auth_provider when 'google' then 'google' else 'email' end as "signInMethod",
                 age, occupation, cefr_level as "cefrLevel", skill_rank as "skillRank",
                 study_minutes as "studyMinutes", study_time as "studyTime", study_styles as "studyStyles",
                 reminders, onboarded_at as "onboardedAt"
               from users where id = %s""",
            (self.user_id,),
        ).fetchone()

    def update(self, profile: Profile) -> None:
        self.tx.execute(
            "select app.update_profile(%s, %s, %s::numeric, %s::numeric)",
            (profile.display_name, profile.phone, profile.current_band, profile.target_band),
        )

    def complete_setup(self, setup: Setup, now: datetime) -> None:
        self.tx.execute(
            """select app.complete_setup(%s, %s::smallint, %s, %s, %s::numeric, %s, %s::text[],
                 %s::smallint, %s, %s::text[], %s, %s)""",
            (
                setup.display_name,
                setup.age,
                setup.occupation,
                setup.referral_source,
                setup.target_band,
                setup.cefr_level,
                setup.skill_rank,
                setup.study_minutes,
                setup.study_time,
                setup.study_styles,
                setup.reminders,
                now,
            ),
        )

    def save_photo(self, jpeg: bytes, now: datetime) -> None:
        self.tx.execute("select app.set_photo(%s, %s)", (jpeg, now))

    def photo(self) -> bytes | None:
        [row] = self.tx.execute("select app.my_photo() as jpeg").fetchall()
        return None if row["jpeg"] is None else bytes(row["jpeg"])
