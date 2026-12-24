"""Rules of accounts and setup without a database, and queries that must not lean on row-level security."""

from uuid import UUID

import pytest

from conftest import Harness
from npa_api.classroom.domain.invite_code import INVITE_ALPHABET, new_invite_code
from npa_api.identity.domain.account import check_google_sign_in, check_pending, check_student
from npa_api.identity.domain.setup import Setup
from npa_api.identity.infrastructure.consents import PostgresConsents, has_consent
from npa_api.identity.infrastructure.teachers import PostgresTeachers
from npa_api.shared.domain.errors import DomainError

FULL = Setup(
    display_name="An",
    age=18,
    occupation="school",
    referral_source="friend",
    target_band=5.0,
    cefr_level="A1",
    skill_rank=["writing", "reading", "speaking", "listening"],
    study_minutes=10,
    study_time="noon",
    study_styles=["video", "tutor", "video"],
    reminders=False,
)


def test_a_student_is_an_adult_who_agreed() -> None:
    check_student(age_group="18_plus", core_learning=True)
    for age_group in ("under_18", None):
        with pytest.raises(DomainError, match="^age_restricted$"):
            check_student(age_group=age_group, core_learning=False)
    with pytest.raises(DomainError, match="^consent_required$"):
        check_student(age_group="18_plus", core_learning=False)


def test_status_decides_google_sign_in_and_approval() -> None:
    check_google_sign_in("active")
    with pytest.raises(DomainError, match="^teacher_pending$"):
        check_google_sign_in("pending")
    with pytest.raises(DomainError, match="^invalid_credentials$"):
        check_google_sign_in("locked")
    check_pending("pending")
    for status in ("active", "locked"):
        with pytest.raises(DomainError, match="^not_pending$"):
            check_pending(status)


def test_setup_keeps_the_ranking_and_tidies_the_styles() -> None:
    answers = FULL.answers_of("student")
    assert answers.skill_rank == ["writing", "reading", "speaking", "listening"]
    assert answers.study_styles == ["tutor", "video"]
    assert FULL.answers_of("teacher") == Setup("An", 18)
    with pytest.raises(DomainError, match="^setup_incomplete$"):
        Setup("An", 18).answers_of("student")


def test_invite_codes_are_easy_to_read_aloud() -> None:
    assert not set(INVITE_ALPHABET) & set("0O1I")
    code = new_invite_code()
    assert len(code) == 8 and set(code) <= set(INVITE_ALPHABET)


def test_queries_name_the_caller_themselves(h: Harness) -> None:
    """The owner connection skips row-level security, so only the condition in the query is left."""
    me = h.create_user("rules-me@test.local", "teacher")
    other = h.create_user("rules-other@test.local", "teacher")
    admin = h.create_user("rules-admin@test.local", "admin")

    def as_user(user: UUID) -> tuple[list[bool], bool]:
        with h.db.owner_pool.connection() as conn:
            conn.execute("select set_config('app.user_id', %s, true)", (str(user),))
            history = PostgresConsents(conn).history()
            return [row["granted"] for row in history], has_consent(conn, "ai_processing")

    with h.db.owner_pool.connection() as conn:
        conn.execute("select set_config('app.user_id', %s, true)", (str(other),))
        PostgresConsents(conn).record("ai_processing", True)
        teachers = PostgresTeachers(conn)
        assert (teachers.lock_status(other), teachers.lock_status(admin)) == ("active", None)
    assert as_user(other) == ([True], True)
    assert as_user(me) == ([], False)
