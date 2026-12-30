"""What sign-in, profile, consent and teacher admin promise: exact answers, cookies, one-time tokens,
transactions and what never reaches the log. Mail and Google are always fakes."""

import asyncio
import hashlib
import logging
import re
import subprocess
import sys
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any
from uuid import UUID

import httpx
import pytest
from fakes import FakeGoogle
from fastapi.testclient import TestClient
from test_assignment_contract import answer, error, while_locked
from test_google_auth import _student as sign_up
from test_google_auth import _ticket as ticket_for
from test_invites_consent import World, enrolled, w  # noqa: F401
from test_profile_setup import JPEG, STUDENT, _raw

from conftest import PASSWORD, Harness, Mail, Result
from npa_api.app import build_app
from npa_api.cli import create_admin_command, password_link_command
from npa_api.server import ConsoleMailer, TokenInfoVerifier, create_app
from npa_api.shared.infrastructure.logs import quiet_http_logs
from npa_api.testing import url_for

NO_ID = "00000000-0000-4000-8000-000000000001"
NEW_PASSWORD = "a-brand-new-password"
SENT = "select action, actor_id, before, after from audit_log where entity_id = %s order by created_at, id"
_n = count(1)


def fresh(name: str) -> str:
    return f"id-{name}{next(_n)}@test.local"


def login(h: Harness, email: str, password: str = PASSWORD) -> Result:
    return h.call(None, "POST", "/api/auth/login", {"email": email, "password": password})


def google(h: Harness, email: str, name: str = "G") -> Result:
    return h.call(None, "POST", "/api/auth/google", {"credential": f"ok:{email}:{name}"})


def forgot(h: Harness, email: str) -> Result:
    return h.call(None, "POST", "/api/auth/forgot", {"email": email})


def reset(h: Harness, token: str, password: str = NEW_PASSWORD) -> Result:
    return h.call(None, "POST", "/api/auth/reset", {"token": token, "password": password})


def onboard(h: Harness, body: dict[str, Any]) -> Result:
    return h.call(None, "POST", "/api/onboarding", body)


def teacher_form(ticket: str, **extra: Any) -> dict[str, Any]:
    return {"ticket": ticket, "role": "teacher", "displayName": "Lan", **extra}


def status_of(h: Harness, email: str) -> str | None:
    rows = h.owner_rows("select status from users where email = %s", (email,))
    return rows[0]["status"] if rows else None


def audit(h: Harness, entity: Any) -> list[tuple[str, Any, Any, Any]]:
    rows = h.owner_rows(SENT, (str(entity),))
    return [(r["action"], r["actor_id"], r["before"], r["after"]) for r in rows]


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@pytest.fixture(scope="module")
def admin_id(h: Harness) -> UUID:
    return h.create_user("id-admin@test.local", "admin")


@pytest.fixture(scope="module")
def admin(h: Harness, admin_id: UUID) -> str:
    return h.login("id-admin@test.local")


@pytest.fixture
def crashing(h: Harness) -> Iterator[None]:
    """Unexpected errors come back as the 500 a client sees, not as an exception in the test."""
    original = h.client
    h.client = TestClient(h.app, raise_server_exceptions=False)
    yield
    h.client = original


@contextmanager
def without(h: Harness, grant: str, role: str) -> Iterator[None]:
    """The database refuses one call, as if it had failed there."""
    h.owner_rows(f"revoke {grant} from {role}")
    try:
        yield
    finally:
        h.owner_rows(f"grant {grant} to {role}")


CREATE_SESSION = "execute on function app.session_create(uuid, text, timestamptz)"
CREATE_RESET = "execute on function app.reset_create(text, text, timestamptz, timestamptz)"


# ---- Password sign-in ----


def test_every_refused_login_looks_the_same(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    active, locked, pending = fresh("in"), fresh("in"), fresh("in")
    h.create_user(active, "teacher")
    h.create_user(locked, "teacher", status="locked")
    h.create_user(pending, "teacher", status="pending")
    odd = fresh("in")
    h.db.insert_user(odd, "teacher", password_hash="unused")
    work: list[Any] = []
    real = hashlib.scrypt

    def spy(password: bytes, **kwargs: Any) -> bytes:
        work.append({k: v for k, v in kwargs.items() if k != "salt"} | {"salt": len(kwargs["salt"])})
        return real(password, **kwargs)

    monkeypatch.setattr(hashlib, "scrypt", spy)
    tries = [(active, "wrong"), (fresh("nobody"), "wrong"), (locked, PASSWORD), (pending, PASSWORD)]
    refused = [login(h, *pair) for pair in tries]
    assert [answer(r) for r in refused] == [error(401, "invalid_credentials")] * 4
    assert all("set-cookie" not in r.headers for r in refused)
    # The unknown email costs one password check with the same settings.
    settings = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32, "salt": 16}
    assert work == [settings] * 4
    # A stored hash that cannot be read is a wrong password, not a crash.
    assert answer(login(h, odd)) == error(401, "invalid_credentials")


def test_the_hash_for_unknown_emails_is_ready_before_the_first_request() -> None:
    code = """if True:
        import hashlib, sys
        real, calls = hashlib.scrypt, []
        hashlib.scrypt = lambda *a, **k: calls.append(1) or real(*a, **k)
        import npa_api.app
        sys.exit(len(calls) != 1)"""
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_passwords_stored_before_the_move_still_work(h: Harness) -> None:
    email = fresh("old")
    stored = "scrypt$32768$8$1$0Vp8palYJNHYgsvAmf13Iw$v5LhciBFYrbfpQD7QHc32ib_0MBMAbBJxKK_OAr4MIY"
    h.db.insert_user(email, "teacher", password_hash=stored)
    assert login(h, email, unicodedata.normalize("NFC", "Mật khẩu cũ 1")).status == 200
    assert login(h, email, unicodedata.normalize("NFD", "Mật khẩu cũ 1")).status == 200
    assert login(h, email, "Mat khau cu 1").status == 401


def test_new_passwords_keep_the_stored_format(h: Harness) -> None:
    email = fresh("format")
    h.create_user(email, "teacher")
    forgot(h, email)
    assert reset(h, h.last_token()).status == 204
    [row] = h.owner_rows("select password_hash from users where email = %s", (email,))
    assert re.fullmatch(r"scrypt\$32768\$8\$1\$[\w-]{22}\$[\w-]{43}", row["password_hash"])


# ---- Session cookie ----

COOKIE = r"npa_session=([\w-]{43}); HttpOnly; Max-Age=1209600; Path=/; SameSite=lax"


def test_the_session_cookie_is_the_same_from_every_way_in(h: Harness, w: World) -> None:  # noqa: F811
    email = fresh("cookie")
    uid = h.create_user(email, "teacher")
    ticket = ticket_for(h, fresh("cookie"))["ticket"]
    by_password, by_google = login(h, email), google(h, email)
    by_sign_up = onboard(h, sign_up(ticket, w.code))
    assert answer(by_password) == (200, {"id": str(uid)})
    assert answer(by_google) == (200, {"id": str(uid), "next": "home"})
    assert by_sign_up.status == 201
    student = by_sign_up.json["id"]
    assert by_sign_up.json == {"id": student, "status": "active"}
    for res, user in ((by_password, str(uid)), (by_google, str(uid)), (by_sign_up, student)):
        [cookie] = res.headers.get_list("set-cookie")
        found = re.fullmatch(COOKIE, cookie)
        assert found, cookie
        # Only the hash is stored, for 14 days.
        [row] = h.owner_rows("select * from sessions where token_hash = %s", (sha(found[1]),))
        assert (str(row["user_id"]), row["expires_at"]) == (user, h.now + timedelta(days=14))
        assert found[1] not in str(row)


@pytest.mark.parametrize(
    ("env", "secure"), [("production", True), ("prod", True), ("development", False), (None, False)]
)
def test_the_cookie_is_secure_in_production(
    h: Harness, monkeypatch: pytest.MonkeyPatch, env: str | None, secure: bool
) -> None:
    email = fresh("secure")
    h.create_user(email, "teacher")
    for name in ("APP_ENV", "GOOGLE_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)
    if env:
        monkeypatch.setenv("APP_ENV", env)
    monkeypatch.setenv("DATABASE_URL", url_for(h.db.name, "npa_app"))
    with TestClient(create_app()) as client:
        res = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert client.get("/api/auth/config").json() == {"googleClientId": None}
        off = client.post("/api/auth/google", json={"credential": "x"})
    assert (off.status_code, off.json()) == (503, {"error": "google_unavailable"})
    assert re.fullmatch(COOKIE + ("; Secure" if secure else ""), res.headers["set-cookie"])


def test_the_cookie_from_sign_up_is_secure_too(h: Harness, w: World) -> None:  # noqa: F811
    app = build_app(
        pool=h.db.app_pool,
        mailer=h,
        public_url="",
        secure_cookies=True,
        now=lambda: h.now,
        rate_limit=False,
        google=FakeGoogle(),
    )
    client = TestClient(app)
    email = fresh("secure")
    ticket = client.post("/api/auth/google", json={"credential": f"ok:{email}:S"}).json()["ticket"]
    made = client.post("/api/onboarding", json=sign_up(ticket, w.code))
    again = client.post("/api/auth/google", json={"credential": f"ok:{email}:S"})
    for res in (made, again):
        assert re.fullmatch(COOKIE + "; Secure", res.headers["set-cookie"])


def test_logout_revokes_this_session_and_always_clears_the_cookie(h: Harness) -> None:
    email = fresh("out")
    h.create_user(email, "teacher")
    here, elsewhere = h.login(email), h.login(email)
    for cookie in (here, here, "npa_session=forged", "npa_session=", None):
        res = h.call(cookie, "POST", "/api/auth/logout")
        assert answer(res) == (204, None)
        assert re.fullmatch(
            r'npa_session=""; expires=[^;]+; Max-Age=0; Path=/; SameSite=lax', res.headers["set-cookie"]
        )
    assert h.call(here, "GET", "/api/me").status == 401
    assert h.call(elsewhere, "GET", "/api/me").status == 200
    [row] = h.owner_rows(
        "select revoked_at from sessions where token_hash = %s", (sha(here.partition("=")[2]),)
    )
    assert row["revoked_at"] == h.now


# ---- Forgotten password ----


def link_text(lasts: str, link: str) -> str:
    return f"""Chào bạn,

Dùng liên kết ở cuối email này để đặt mật khẩu cho tài khoản PANXG English của bạn.

Liên kết dùng được một lần, trong {lasts} kể từ lúc gửi. Nhận nhiều email thì chỉ liên kết mới nhất dùng \
được. Ai có liên kết cũng đặt được mật khẩu, nên đừng chuyển tiếp email này.

Bạn không yêu cầu? Hãy bỏ qua email này, mật khẩu của bạn không đổi.

{link}"""


def test_forgot_always_answers_204_and_mails_only_active_accounts(h: Harness) -> None:
    active, locked, pending = fresh("forgot"), fresh("forgot"), fresh("forgot")
    h.create_user(active, "teacher")
    h.create_user(locked, "teacher", status="locked")
    h.create_user(pending, "teacher", status="pending")
    before = len(h.mail)
    for email in (locked, pending, fresh("nobody"), active):
        assert answer(forgot(h, email)) == (204, None)
    [mail] = h.mail[before:]
    token = h.last_token()
    assert re.fullmatch(r"[\w-]{43}", token)
    assert (mail.to, mail.subject) == (active, "Đặt lại mật khẩu")
    assert mail.text == link_text("1 giờ", f"http://app.test/reset-password?token={token}")
    [row] = h.owner_rows("select * from password_resets where token_hash = %s", (sha(token),))
    assert row["expires_at"] == h.now + timedelta(hours=1)
    assert token not in str(row)


def test_a_reset_link_works_once_and_only_the_latest_one(h: Harness) -> None:
    email, other = fresh("once"), fresh("once")
    h.create_user(email, "teacher")
    h.create_user(other, "teacher")
    sessions, bystander = [h.login(email), h.login(email)], h.login(other)
    forgot(h, email)
    first = h.last_token()
    with h.later(hours=1):
        forgot(h, email)
    latest = h.last_token()
    refused = error(400, "invalid_token")
    assert answer(reset(h, first)) == refused  # by the clock of `h` its hour is not over
    assert login(h, email).status == 200  # a refused link changes nothing
    res = reset(h, latest)
    assert answer(res) == (204, None)
    assert "set-cookie" not in res.headers
    assert [h.call(c, "GET", "/api/me").status for c in (*sessions, bystander)] == [401, 401, 200]
    for token in (latest, "never-sent"):
        assert answer(reset(h, token, "yet-another-password")) == refused
    assert (login(h, email).status, login(h, email, NEW_PASSWORD).status) == (401, 200)


def test_nobody_can_end_a_link_or_fill_an_inbox_by_asking_again(h: Harness) -> None:
    h.create_user(email := fresh("again"), "teacher")
    forgot(h, email)
    link, sent = h.last_token(), len(h.mail)
    for minutes in (0, 5, 30, 59):
        with h.later(minutes=minutes):
            for asked in (email, email.upper()):
                assert answer(forgot(h, asked)) == (204, None)
    assert len(h.mail) == sent
    with h.later(minutes=59):
        assert reset(h, link).status == 204
    with h.later(minutes=60):
        forgot(h, email)
        assert reset(h, h.last_token(), "yet-another-password").status == 204
    assert len(h.mail) == sent + 1


def test_an_account_made_after_its_email_was_asked_for_gets_its_link(h: Harness) -> None:
    email = fresh("soon")
    forgot(h, email)
    h.create_user(email, "teacher")
    sent = len(h.mail)
    forgot(h, email)
    assert [mail.to for mail in h.mail[sent:]] == [email]


def test_a_mail_that_failed_can_be_asked_for_again_after_five_minutes(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    h.create_user(email := fresh("failed"), "teacher")
    with monkeypatch.context() as broken:
        tried = failing_mail(h, broken)
        forgot(h, email)
        forgot(h, email)
        assert len(tried) == 1
    sent = len(h.mail)
    with h.later(minutes=4):
        forgot(h, email)
    assert len(h.mail) == sent
    with h.later(minutes=5):
        forgot(h, email)
        assert reset(h, h.last_token()).status == 204


def test_links_and_tickets_end_at_their_exact_time(h: Harness, admin: str) -> None:
    email, invited = fresh("time"), fresh("time")
    h.create_user(email, "teacher")
    body = {"email": invited, "displayName": "T"}
    for hours, send in (
        (1, lambda: forgot(h, email)),
        (72, lambda: h.call(admin, "POST", "/api/admin/teachers", body)),
    ):
        assert send().status in (201, 204)
        with h.later(hours=hours):
            assert answer(reset(h, h.last_token())) == error(400, "invalid_token")
        with h.later(hours=hours, microseconds=-1):
            assert reset(h, h.last_token()).status == 204
    ticket = ticket_for(h, fresh("time"))["ticket"]
    [row] = h.owner_rows("select * from signup_tickets where token_hash = %s", (sha(ticket),))
    assert ticket not in str(row)
    with h.later(minutes=30):
        assert answer(onboard(h, teacher_form(ticket))) == error(400, "ticket_invalid")
    with h.later(minutes=30, microseconds=-1):
        assert onboard(h, teacher_form(ticket)).status == 202


def failing_mail(h: Harness, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    tried: list[Any] = []

    def fail(mail: Any) -> None:
        tried.append(mail)
        raise RuntimeError("mail server is down")

    monkeypatch.setattr(h, "send", fail)
    return tried


def test_a_failed_mail_is_hidden_from_the_visitor(
    h: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    email = fresh("nomail")
    h.create_user(email, "teacher")
    tried = failing_mail(h, monkeypatch)
    assert answer(forgot(h, email)) == (204, None)
    assert len(tried) == 1
    [record] = [r for r in caplog.records if r.name.startswith("npa")]
    assert (record.name, record.levelname, record.getMessage()) == (
        "npa.auth",
        "ERROR",
        "Could not send password link",
    )


def test_a_database_error_in_forgot_is_not_hidden(h: Harness, crashing: None) -> None:
    email = fresh("nodb")
    h.create_user(email, "teacher")
    before = len(h.mail)
    with without(h, CREATE_RESET, "npa_app"):
        assert answer(forgot(h, email)) == error(500, "internal_error")
    assert len(h.mail) == before


# ---- Google ----


def test_google_answers_by_account_status(h: Harness) -> None:
    for status, expected in (
        ("pending", error(403, "teacher_pending")),
        ("locked", error(401, "invalid_credentials")),
    ):
        email = fresh("gs")
        h.create_user(email, "teacher", status=status)
        res = google(h, email)
        assert answer(res) == expected
        assert "set-cookie" not in res.headers
        [row] = h.owner_rows("select avatar_url from users where email = %s", (email,))
        assert row["avatar_url"] is None
    for credential, expected in (
        ("bad", error(401, "invalid_google_token")),
        ("down:", error(503, "google_unavailable")),
    ):
        assert answer(h.call(None, "POST", "/api/auth/google", {"credential": credential})) == expected


@pytest.mark.parametrize(
    ("name", "shown"),
    [("  Fresh Face ", "Fresh Face"), ("   ", None), ("", None), ("n" * 130, "n" * 120)],
)
def test_the_sign_up_ticket_shows_who_google_saw(h: Harness, name: str, shown: str | None) -> None:
    email = fresh("Seen").replace("id-", "ID-")
    res = google(h, email, name)
    ticket = res.json["ticket"]
    assert re.fullmatch(r"[\w-]{43}", ticket)
    shown = shown or email.split("@")[0]
    picture = f"https://pic.test/{email.lower()}.png"
    assert answer(res) == (
        200,
        {
            "next": "onboarding",
            "ticket": ticket,
            "email": email.lower(),
            "name": shown,
            "avatarUrl": picture,
        },
    )
    [row] = h.owner_rows("select * from signup_tickets where token_hash = %s", (sha(ticket),))
    assert (row["email"], row["name"], row["avatar_url"]) == (email.lower(), shown, picture)
    assert status_of(h, email.lower()) is None


CLAIMS = {
    "aud": "the-client",
    "iss": "https://accounts.google.com",
    "email": "id-claims@test.local",
    "email_verified": "true",
    "name": "Claims",
    "picture": "https://pic.test/c.png",
}


def real_verifier(h: Harness, reply: Callable[[httpx.Request], httpx.Response]) -> TestClient:
    """The real verifier over a fake network."""
    verifier = TokenInfoVerifier("the-client", httpx.Client(transport=httpx.MockTransport(reply)))
    app = build_app(
        pool=h.db.app_pool,
        mailer=h,
        public_url="",
        secure_cookies=False,
        now=lambda: h.now,
        rate_limit=False,
        google=verifier,
    )
    return TestClient(app)


@pytest.mark.parametrize(
    ("changed", "name", "picture"),
    [
        ({}, "Claims", "https://pic.test/c.png"),
        ({"iss": "accounts.google.com", "email_verified": True}, "Claims", "https://pic.test/c.png"),
        ({"name": None, "picture": None}, "id-claims", None),
        ({"name": 5, "picture": "http://pic.test/c.png"}, "id-claims", None),
        ({"picture": 5}, "Claims", None),
    ],
)
def test_a_good_google_token(h: Harness, changed: Any, name: str, picture: str | None) -> None:
    asked: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, json=CLAIMS | changed)

    client = real_verifier(h, reply)
    assert client.get("/api/auth/config").json() == {"googleClientId": "the-client"}
    res = client.post("/api/auth/google", json={"credential": "a.b.c"})
    assert res.status_code == 200
    body = res.json()
    assert (body["email"], body["name"], body["avatarUrl"]) == ("id-claims@test.local", name, picture)
    [request] = asked
    assert str(request.url) == "https://oauth2.googleapis.com/tokeninfo?id_token=a.b.c"


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, json=CLAIMS | {"aud": "another-client"}),
        httpx.Response(200, json=CLAIMS | {"iss": "https://evil.test"}),
        httpx.Response(200, json=CLAIMS | {"email_verified": "false"}),
        httpx.Response(200, json={k: v for k, v in CLAIMS.items() if k != "email_verified"}),
        httpx.Response(200, json=CLAIMS | {"email": ""}),
        httpx.Response(200, json=CLAIMS | {"email": 5}),
        httpx.Response(200, text="not json"),
        httpx.Response(400, json=CLAIMS),
        httpx.Response(302, json=CLAIMS),
    ],
)
def test_a_refused_google_token(h: Harness, reply: httpx.Response) -> None:
    res = real_verifier(h, lambda _: reply).post("/api/auth/google", json={"credential": "x"})
    assert (res.status_code, res.json()) == (401, {"error": "invalid_google_token"})


def test_google_out_of_reach(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    for reply in (refuse, lambda _: httpx.Response(500, json=CLAIMS)):
        res = real_verifier(h, reply).post("/api/auth/google", json={"credential": "x"})
        assert (res.status_code, res.json()) == (503, {"error": "google_unavailable"})
    log = [(r.name, r.levelname, r.getMessage()) for r in caplog.records if r.name.startswith("npa")]
    assert log == [("npa.google", "WARNING", "Google tokeninfo unreachable: no route")]


@contextmanager
def server_logging(caplog: pytest.LogCaptureFixture) -> Iterator[TestClient]:
    """The app with the logging `create_app` sets up. pytest's own root handlers would skip that setup, so
    they step aside, and caplog comes back after it to see every record that reaches a handler."""
    loggers = [logging.getLogger(name) for name in (None, "httpx", "httpcore")]
    levels, handlers = [logger.level for logger in loggers], loggers[0].handlers[:]
    loggers[0].handlers.clear()
    for logger, level in zip(loggers, (logging.WARNING, logging.NOTSET, logging.NOTSET), strict=True):
        logger.setLevel(level)
    try:
        app = create_app()
        loggers[0].addHandler(caplog.handler)
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client
    finally:
        loggers[0].handlers[:] = handlers
        for logger, level in zip(loggers, levels, strict=True):
            logger.setLevel(level)


@pytest.mark.parametrize(
    ("reply", "status", "own_log"),
    [
        (httpx.Response(200, json=CLAIMS), 200, None),
        (httpx.Response(400, json={"error": "invalid_token"}), 401, None),
        (httpx.ConnectError("no route"), 503, "Google tokeninfo unreachable: no route"),
        (httpx.Response(200, json=["not claims"]), 500, "Unhandled error"),  # logged with its traceback
    ],
)
def test_the_google_token_never_reaches_the_server_log(
    h: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    reply: httpx.Response | httpx.ConnectError,
    status: int,
    own_log: str | None,
) -> None:
    token = "fake-header.fake-claims.fake-signature"
    asked: list[str] = []

    def network(_: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["id_token"])
        if isinstance(reply, httpx.ConnectError):
            raise reply
        return reply

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", network)
    monkeypatch.setenv("DATABASE_URL", url_for(h.db.name, "npa_app"))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLAIMS["aud"])
    with server_logging(caplog) as client:
        assert client.post("/api/auth/google", json={"credential": token}).status_code == status
        assert logging.getLogger("npa.auth").isEnabledFor(logging.INFO)
    assert asked == [token]
    assert "fake-" not in caplog.text
    own = [r.getMessage() for r in caplog.records if r.name.startswith("npa")]
    assert own == ([own_log] if own_log else [])


def test_the_google_photo_is_saved_even_when_the_session_fails(h: Harness, crashing: None) -> None:
    email = fresh("touch")
    h.create_user(email, "teacher")
    with without(h, CREATE_SESSION, "npa_app"):
        res = google(h, email)
    assert answer(res) == error(500, "internal_error")
    assert "set-cookie" not in res.headers
    [row] = h.owner_rows("select avatar_url from users where email = %s", (email,))
    assert row["avatar_url"] == f"https://pic.test/{email}.png"


# ---- Sign-up after Google ----


def test_the_first_missing_answer_decides_the_error(h: Harness, w: World) -> None:  # noqa: F811
    email = fresh("order")
    t = ticket_for(h, email)["ticket"]
    no = {"core_learning": False, "ai_processing": True}
    for form, expected in (
        (sign_up(t, "X", inviteCode=None, ageGroup=None, consents=None), error(400, "invite_required")),
        (sign_up(t, "NOPE2222", ageGroup=None, consents=None), error(403, "age_restricted")),
        (sign_up(t, "NOPE2222", ageGroup="under_18", consents=no), error(403, "age_restricted")),
        (sign_up(t, "NOPE2222", consents=None), error(400, "consent_required")),
        (sign_up(t, "NOPE2222", consents=no), error(400, "consent_required")),
        (sign_up("wrong", "NOPE2222"), error(400, "ticket_invalid")),
        (sign_up(t, "NOPE2222"), error(404, "invite_invalid")),
    ):
        res = onboard(h, form)
        assert answer(res) == expected
        assert "set-cookie" not in res.headers
    assert status_of(h, email) is None
    assert onboard(h, sign_up(t, w.code)).status == 201


def test_a_bad_code_is_named_only_at_onboarding(h: Harness, w: World) -> None:  # noqa: F811
    body = {
        "email": fresh("bad"),
        "password": PASSWORD,
        "displayName": "M",
        "ageGroup": "18_plus",
        "consents": {"core_learning": True, "ai_processing": False},
    }
    res = h.call(None, "POST", "/api/invites/NOPE2222/register", body)
    assert answer(res) == error(404, "not_found")


@pytest.mark.parametrize("role", ["student", "teacher"])
def test_an_email_taken_meanwhile(h: Harness, w: World, role: str) -> None:  # noqa: F811
    email = fresh("taken")
    t = ticket_for(h, email)["ticket"]
    uid = h.create_user(email, "teacher")
    form = sign_up(t, w.code) if role == "student" else teacher_form(t)
    assert answer(onboard(h, form)) == error(409, "email_taken")
    h.owner_rows("delete from users where id = %s", (uid,))
    assert onboard(h, form).status in (201, 202)  # the ticket was not spent


def test_what_student_sign_up_stores(h: Harness, w: World) -> None:  # noqa: F811
    email = fresh("stored")
    t = ticket_for(h, email)["ticket"]
    consents = {"core_learning": True, "ai_processing": True}
    res = onboard(h, sign_up(t, w.code, consents=consents, currentBand=0, phone="  0912 345 678 "))
    uid, cookie = res.json["id"], res.headers["set-cookie"].split(";")[0]
    me = h.call(cookie, "GET", "/api/me").json
    assert me == {
        "id": uid,
        "email": email,
        "displayName": "Kid Edited",
        "role": "student",
        "avatarUrl": f"https://pic.test/{email}.png",
        "phone": "0912 345 678",
        "referralSource": "tiktok",
        "currentBand": 0.0,
        "targetBand": 7.0,
        "createdAt": me["createdAt"],
        "signInMethod": "google",
        **dict.fromkeys(
            ("age", "occupation", "cefrLevel", "skillRank", "studyMinutes", "studyTime", "studyStyles")
        ),
        "reminders": None,
        "onboardedAt": None,
    }
    rows = h.owner_rows("select purpose, terms_version, granted from consents where user_id = %s", (uid,))
    assert sorted(tuple(r.values()) for r in rows) == [
        ("ai_processing", "draft-2026-11", True),
        ("core_learning", "draft-2026-11", True),
    ]
    [row] = h.owner_rows("select age_confirmed_at from users where id = %s", (uid,))
    assert row["age_confirmed_at"] == h.now


def test_a_student_may_refuse_ai_processing(h: Harness, w: World) -> None:  # noqa: F811
    t = ticket_for(h, fresh("no-ai"))["ticket"]
    consents = {"core_learning": True, "ai_processing": False}
    res = onboard(h, sign_up(t, w.code, consents=consents))
    assert res.status == 201
    rows = h.owner_rows("select purpose, granted from consents where user_id = %s", (res.json["id"],))
    assert sorted(tuple(r.values()) for r in rows) == [("ai_processing", False), ("core_learning", True)]


def test_a_teacher_waits_without_a_session(h: Harness) -> None:
    email = fresh("wait")
    t = ticket_for(h, email)["ticket"]
    # What only students answer is not asked of a teacher.
    form = teacher_form(t, phone="0912345678", referralSource="friend", ageGroup="under_18", currentBand=5)
    res = onboard(h, form)
    assert answer(res) == (202, {"status": "pending"})
    assert "set-cookie" not in res.headers
    [row] = h.owner_rows("select * from users where email = %s", (email,))
    assert (row["role"], row["status"], row["phone"], row["referral_source"]) == (
        "teacher",
        "pending",
        "0912345678",
        "friend",
    )
    assert (row["display_name"], row["auth_provider"], row["current_band"]) == ("Lan", "google", None)
    assert answer(onboard(h, form)) == error(400, "ticket_invalid")


def test_the_account_stays_when_the_session_fails(h: Harness, w: World, crashing: None) -> None:  # noqa: F811
    email = fresh("half")
    t = ticket_for(h, email)["ticket"]
    with without(h, CREATE_SESSION, "npa_app"):
        assert answer(onboard(h, sign_up(t, w.code))) == error(500, "internal_error")
    assert status_of(h, email) == "active"
    assert google(h, email).json["next"] == "home"


# ---- Own profile ----


def test_everyone_reads_and_edits_only_their_own_profile(h: Harness) -> None:
    # Their database roles also see other people: an admin all teachers, a teacher their students.
    teacher_mail, admin_mail = fresh("me"), fresh("me")
    teacher = h.create_user(teacher_mail, "teacher")
    h.create_user(fresh("me"), "student", teacher)
    h.owner_rows("update users set phone = '0900000000' where id = %s", (teacher,))  # now stored last
    boss = h.create_user(admin_mail, "admin")
    for email, uid, role in ((teacher_mail, teacher, "teacher"), (admin_mail, boss, "admin")):
        cookie = h.login(email)
        got = h.call(cookie, "GET", "/api/me")
        assert (got.status, got.json["id"], got.json["role"]) == (200, str(uid), role)
        assert (got.json["avatarUrl"], got.json["signInMethod"]) == (None, "email")
        body = {"displayName": " New ", "phone": " +84 912 345 678 ", "currentBand": 5.5, "targetBand": 8}
        changed = h.call(cookie, "PATCH", "/api/me", body)
        new = {"displayName": "New", "phone": "+84 912 345 678", "currentBand": 5.5, "targetBand": 8.0}
        assert answer(changed) == (200, got.json | new)
        assert h.call(cookie, "GET", "/api/me").json == changed.json
        # Whatever is left out is cleared, and a blank phone is no phone.
        cleared = h.call(cookie, "PATCH", "/api/me", {"displayName": "New", "phone": "  "})
        assert cleared.json == changed.json | dict.fromkeys(("phone", "currentBand", "targetBand"))


@pytest.fixture(scope="module")
def unready(h: Harness, w: World) -> str:  # noqa: F811
    """A student who never finishes: every refused setup must leave the account as it was."""
    return enrolled(h, w)[2]


@pytest.mark.parametrize("missing", [k for k in STUDENT if k not in ("displayName", "age")])
@pytest.mark.parametrize("how", ["left out", "null"])
def test_a_student_answers_every_setup_question(h: Harness, unready: str, missing: str, how: str) -> None:
    body = {k: v for k, v in STUDENT.items() if k != missing} | ({missing: None} if how == "null" else {})
    assert answer(h.call(unready, "POST", "/api/me/setup", body)) == error(400, "setup_incomplete")
    assert h.call(unready, "GET", "/api/me").json["onboardedAt"] is None


def test_skills_are_ranked_once_each(h: Harness, unready: str) -> None:
    for skills in (
        ["reading", "reading", "writing", "speaking"],
        ["reading", "writing", "speaking"],
        ["reading", "listening", "speaking", "writing", "writing"],
        [],
    ):
        res = h.call(unready, "POST", "/api/me/setup", STUDENT | {"skillRank": skills})
        assert answer(res) == error(400, "setup_incomplete")


def test_what_setup_stores(h: Harness, w: World) -> None:  # noqa: F811
    cookie = enrolled(h, w)[2]
    before = h.call(cookie, "GET", "/api/me").json
    body = STUDENT | {
        "skillRank": ["writing", "speaking", "listening", "reading"],
        "studyStyles": ["video", "tutor", "exercise", "tutor"],
        "reminders": False,
    }
    res = h.call(cookie, "POST", "/api/me/setup", body)
    done = body | {"studyStyles": ["exercise", "tutor", "video"], "onboardedAt": res.json["onboardedAt"]}
    assert answer(res) == (200, before | done)
    assert res.json["onboardedAt"] == "2026-11-22T03:00:00Z"
    with h.later(days=1):
        again = h.call(cookie, "POST", "/api/me/setup", body | {"studyStyles": [], "age": 20})
    assert again.json == res.json | {"studyStyles": [], "age": 20}


def test_student_answers_from_a_teacher_are_dropped(h: Harness) -> None:
    email = fresh("drop")
    h.create_user(email, "teacher")
    cookie = h.login(email)
    before = h.call(cookie, "GET", "/api/me").json
    # Not even a ranking that a student could not send is refused.
    body = STUDENT | {"displayName": "Co", "age": 31, "skillRank": ["reading"]}
    res = h.call(cookie, "POST", "/api/me/setup", body)
    changed = {"displayName": "Co", "age": 31, "onboardedAt": "2026-11-22T03:00:00Z"}
    assert answer(res) == (200, before | changed)


# ---- Photo ----


def photo_user(h: Harness) -> str:
    email = fresh("photo")
    h.create_user(email, "teacher")
    return h.login(email)


def test_photo_answers_and_headers(h: Harness) -> None:
    cookie = photo_user(h)
    before = h.call(cookie, "GET", "/api/me").json
    assert answer(h.call(cookie, "GET", "/api/me/photo")) == error(404, "not_found")
    assert h.call(cookie, "GET", "/api/me").json == before
    res = _raw(h, cookie, "PUT", "/api/me/photo", JPEG, "Image/JPEG ; charset=x")
    version = int(h.now.timestamp() * 1000)
    assert (res.status_code, res.json()) == (200, before | {"avatarUrl": f"/api/me/photo?v={version}"})
    got = _raw(h, cookie, "GET", "/api/me/photo")
    assert (got.status_code, got.content) == (200, JPEG)
    assert {k: v for k, v in got.headers.items() if k != "content-length"} == {
        "cache-control": "private, max-age=31536000, immutable",
        "x-content-type-options": "nosniff",
        "content-type": "image/jpeg",
    }
    second = JPEG[:-3] + b"\x01" + JPEG[-2:]
    with h.later(seconds=1):
        changed = _raw(h, cookie, "PUT", "/api/me/photo", second).json()["avatarUrl"]
    assert changed == f"/api/me/photo?v={version + 1000}"
    assert _raw(h, cookie, "GET", "/api/me/photo").content == second


def test_an_uploaded_photo_wins_over_the_google_one(h: Harness) -> None:
    email = fresh("both")
    h.create_user(email, "teacher")
    cookie = h.login(email)
    assert _raw(h, cookie, "PUT", "/api/me/photo", JPEG).status_code == 200
    google(h, email)
    assert h.call(cookie, "GET", "/api/me").json["avatarUrl"].startswith("/api/me/photo?v=")


def test_only_small_jpegs_are_photos(h: Harness) -> None:
    cookie = photo_user(h)
    smallest = b"\xff\xd8\xff" + b"\x00" * 95 + b"\xff\xd9"
    for data, kind in (
        (JPEG, "image/png"),
        (JPEG, ""),
        (smallest[:3] + smallest[4:], "image/jpeg"),
        (b"\x00" + JPEG, "image/jpeg"),
        (JPEG + b"\x00", "image/jpeg"),
        (b"", "image/jpeg"),
    ):
        res = _raw(h, cookie, "PUT", "/api/me/photo", data, kind)
        assert (res.status_code, res.json()) == (415, {"error": "not_jpeg"})
    assert _raw(h, cookie, "GET", "/api/me/photo").status_code == 404
    assert _raw(h, cookie, "PUT", "/api/me/photo", smallest).status_code == 200


def test_a_large_photo_is_stopped_midway(h: Harness) -> None:
    cookie = photo_user(h)
    sent: list[int] = []

    def chunks(total: int) -> Iterator[bytes]:
        for _ in range(total):
            sent.append(1)
            yield b"\xff\xd8\xff" + b"\x00" * 1021

    def put(content: Any, **headers: str) -> tuple[int, Any]:
        sent.clear()
        h.client.cookies.clear()
        headers = {"cookie": cookie, "content-type": "image/jpeg", **headers}
        res = h.client.put("/api/me/photo", content=content, headers=headers)
        return res.status_code, res.json()

    assert put(chunks(400)) == error(413, "file_too_large")
    whole = b"\xff\xd8\xff" + b"\x00" * (300 * 1024 - 5) + b"\xff\xd9"
    assert put(whole)[0] == 200
    assert put(whole[:-2] + b"\x00\xff\xd9") == error(413, "file_too_large")
    assert put(iter([whole[:-2], b"\x00\xff\xd9"])) == error(413, "file_too_large")


def photo_reads(h: Harness, cookie: str, headers: dict[str, str]) -> tuple[int, int]:
    """Sends endless 100 KB pieces straight to the app: how many it reads, and its status."""
    reads, status = 0, 0

    async def receive() -> dict[str, Any]:
        nonlocal reads
        reads += 1
        assert reads < 20, "the upload is never stopped"
        return {"type": "http.request", "body": b"\xff\xd8\xff" + b"\x00" * 102397, "more_body": True}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        status = message.get("status", status)

    fields = {"cookie": cookie, "content-type": "image/jpeg", **headers}
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": "/api/me/photo",
        "raw_path": b"/api/me/photo",
        "query_string": b"",
        "root_path": "",
        "headers": [(k.encode(), v.encode()) for k, v in fields.items()],
        "client": ("10.0.0.1", 1),
        "server": ("testserver", 80),
    }
    asyncio.run(h.app(scope, receive, send))
    return reads, status


def test_how_much_of_a_large_photo_is_read(h: Harness) -> None:
    cookie = photo_user(h)
    assert photo_reads(h, cookie, {}) == (4, 413)
    # A size that is already too large is refused unread; a size that is no number is ignored.
    assert photo_reads(h, cookie, {"content-length": str(300 * 1024 + 1)}) == (0, 413)
    assert photo_reads(h, cookie, {"content-length": str(300 * 1024)}) == (4, 413)
    assert photo_reads(h, cookie, {"content-length": "many"}) == (4, 413)


# ---- Consent ----


def test_the_latest_decision_counts_and_the_history_stays(h: Harness, w: World) -> None:  # noqa: F811
    cookie, other = enrolled(h, w)[2], enrolled(h, w)[2]
    untouched = h.call(other, "GET", "/api/consents").json

    def ask_ai() -> tuple[int, Any]:
        chat = {"messages": [{"role": "user", "text": "Hi"}]}
        return answer(h.call(cookie, "POST", "/api/chat", chat))

    # Past the consent check the chat has no provider in this app.
    refused, allowed = error(403, "ai_consent_required"), error(503, "chat_unavailable")
    decisions = [("core_learning", True), ("ai_processing", False)]
    assert ask_ai() == refused
    for purpose, granted, chat in (
        ("ai_processing", True, allowed),
        ("core_learning", False, allowed),
        ("ai_processing", False, refused),
        ("core_learning", True, refused),
        ("ai_processing", True, allowed),
    ):
        res = h.call(cookie, "POST", "/api/consents", {"purpose": purpose, "granted": granted})
        assert answer(res) == (204, None)
        decisions.append((purpose, granted))
        assert ask_ai() == chat
        out = h.call(cookie, "GET", "/api/consents").json
        assert out == {
            "termsVersion": "draft-2026-11",
            "current": {"core_learning": True, "ai_processing": False} | dict(decisions),
            "history": out["history"],
        }
        # Sign-up writes its two rows in one statement, so only the later ones have a fixed order.
        assert [(r["purpose"], r["granted"]) for r in out["history"]][2:] == decisions[2:]
        times = [r["createdAt"] for r in out["history"]]
        assert times == sorted(times) and len(times) == len(decisions)
        assert all(
            set(r) == {"purpose", "granted", "termsVersion", "createdAt"}
            and r["termsVersion"] == "draft-2026-11"
            for r in out["history"]
        )
    assert h.call(other, "GET", "/api/consents").json == untouched


def test_no_decision_means_no(h: Harness) -> None:
    email = fresh("none")
    h.create_user(email, "teacher")
    assert answer(h.call(h.login(email), "GET", "/api/consents")) == (
        200,
        {
            "termsVersion": "draft-2026-11",
            "current": {"core_learning": False, "ai_processing": False},
            "history": [],
        },
    )


# ---- Teachers, by an admin ----


def create_teacher(h: Harness, admin: str, email: str) -> Result:
    return h.call(admin, "POST", "/api/admin/teachers", {"email": email, "displayName": " Co Lan "})


def test_a_new_teacher_gets_an_activation_link(h: Harness, admin: str, admin_id: UUID) -> None:
    email = fresh("New")
    before = len(h.mail)
    res = create_teacher(h, admin, email)
    made = {"id": res.json["id"], "email": email.lower(), "displayName": "Co Lan", "status": "active"}
    assert answer(res) == (201, made | {"activationSent": True})
    [mail] = h.mail[before:]
    assert (mail.to, mail.subject) == (email.lower(), "Kích hoạt tài khoản giáo viên")
    link = f"http://app.test/reset-password?token={h.last_token()}"
    assert mail.text == link_text("72 giờ", link)
    assert audit(h, made["id"]) == [("teacher.create", admin_id, None, {"email": email.lower()})]
    # The same email again: no second account, record or mail.
    entries = "select count(*) as n from audit_log"
    count_before = h.owner_rows(entries)
    assert answer(create_teacher(h, admin, email.upper())) == error(409, "email_taken")
    assert (h.owner_rows(entries), len(h.mail)) == (count_before, before + 1)


def test_a_teacher_is_created_even_when_the_mail_fails(
    h: Harness, admin: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    email = fresh("nomail")
    tried = failing_mail(h, monkeypatch)
    res = create_teacher(h, admin, email)
    assert (res.status, res.json["activationSent"], len(tried)) == (201, False, 1)
    assert status_of(h, email) == "active"
    assert len(audit(h, res.json["id"])) == 1


def test_the_account_and_its_record_are_written_together(h: Harness, admin: str, crashing: None) -> None:
    email = fresh("both")
    before = len(h.mail)
    with without(h, "insert on audit_log", "npa_admin"):
        assert answer(create_teacher(h, admin, email)) == error(500, "internal_error")
    assert (status_of(h, email), len(h.mail)) == (None, before)
    # The link comes after that: when it cannot be made, the teacher is there without one.
    with without(h, CREATE_RESET, "npa_app"):
        assert answer(create_teacher(h, admin, email)) == error(500, "internal_error")
    assert (status_of(h, email), len(h.mail)) == ("active", before)


def test_the_list_shows_teachers_only_and_pending_ones_first(h: Harness, admin: str) -> None:
    h.create_user(fresh("list"), "admin")
    first, second, waiting = (fresh("list") for _ in range(3))
    ids = [h.create_user(first, "teacher"), h.create_user(second, "teacher", status="locked")]
    ids.append(h.create_user(waiting, "teacher", status="pending"))
    # The older of the two was stored last.
    h.owner_rows("update users set created_at = '2020-01-02Z' where id = %s", (ids[1],))
    h.owner_rows("update users set created_at = '2020-01-01Z' where id = %s", (ids[0],))
    rows = h.call(admin, "GET", "/api/admin/teachers").json
    teachers = h.owner_rows("select id from users where role = 'teacher'")
    assert {r["id"] for r in rows} == {str(t["id"]) for t in teachers}
    waits = [r["status"] == "pending" for r in rows]
    assert waits == sorted(waits, reverse=True)
    settled = [r for r in rows if r["status"] != "pending"]
    assert [r["id"] for r in settled[:2]] == [str(ids[0]), str(ids[1])]
    assert settled[0] == {
        "id": str(ids[0]),
        "email": first,
        "displayName": first.split("@")[0],
        "status": "active",
        "avatarUrl": None,
        "phone": None,
        "referralSource": None,
        "createdAt": "2020-01-01T00:00:00Z",
    }


def test_only_a_real_change_is_recorded(h: Harness, admin: str, admin_id: UUID) -> None:
    email, other = fresh("lock"), fresh("lock")
    uid, bystander = h.create_user(email, "teacher"), h.create_user(other, "teacher")

    def act(verb: str) -> tuple[int, Any]:
        return answer(h.call(admin, "POST", f"/api/admin/teachers/{uid}/{verb}"))

    assert [act(v) for v in ("unlock", "lock", "lock", "unlock", "unlock")] == [(204, None)] * 5
    lock = ("teacher.lock", admin_id, {"status": "active"}, {"status": "locked"})
    unlock = ("teacher.unlock", admin_id, {"status": "locked"}, {"status": "active"})
    assert audit(h, uid) == [lock, unlock]
    assert act("approve") == error(409, "not_pending")
    # Nobody else changes with them.
    assert act("lock") == (204, None)
    assert status_of(h, other) == "active"
    h.owner_rows("update users set status = 'locked' where id = %s", (bystander,))
    assert act("unlock") == (204, None)
    assert (status_of(h, other), audit(h, bystander)) == ("locked", [])

    waiting = fresh("lock")
    uid = h.create_user(waiting, "teacher", status="pending")
    assert (act("approve"), act("approve")) == ((204, None), error(409, "not_pending"))
    approve = ("teacher.approve", admin_id, {"status": "pending"}, {"status": "active"})
    assert audit(h, uid) == [approve]
    # Refusing a teacher who waits is a lock, and an unlock lets them in.
    uid = h.create_user(fresh("lock"), "teacher", status="pending")
    assert [act("lock"), act("approve")] == [(204, None), error(409, "not_pending")]


@pytest.mark.parametrize("verb", ["lock", "unlock", "approve"])
def test_only_teachers_can_be_locked_or_approved(h: Harness, admin: str, admin_id: UUID, verb: str) -> None:
    teacher = h.create_user(fresh("not"), "teacher")
    student = h.create_user(fresh("not"), "student", teacher)
    for who in (NO_ID, student, admin_id):
        res = h.call(admin, "POST", f"/api/admin/teachers/{who}/{verb}")
        assert answer(res) == error(404, "not_found")


@pytest.mark.parametrize(
    ("status", "verb", "expected"),
    [("active", "lock", (204, None)), ("pending", "approve", error(409, "not_pending"))],
)
def test_the_account_is_locked_before_its_status_is_read(
    h: Harness, admin: str, status: str, verb: str, expected: Any
) -> None:
    uid = h.create_user(fresh("race"), "teacher", status=status)
    res = while_locked(
        h,
        "select 1 from users where id = %(id)s for update",
        "update users set status = 'locked' where id = %(id)s",
        {"id": uid},
        lambda: h.call(admin, "POST", f"/api/admin/teachers/{uid}/{verb}"),
    )
    assert answer(res) == expected
    assert audit(h, uid) == []


# ---- Transactions, and what runs while no connection is open ----

STEP = re.compile(
    r"set local role (\w+)|(?:select|from)\s+app\.(\w+)|(insert into \w+|update \w+|from \w+s\b)"
)
Trace = list[Any]


@pytest.fixture
def ran(h: Harness, monkeypatch: pytest.MonkeyPatch) -> Callable[[], Trace]:
    """What happened since the last call. One list per connection: its role (none: the system) and steps.
    Slow work is a plain word between them, and would stand inside a list if a connection were open."""
    seen: Trace = []
    open_now: list[list[str]] = []
    real, scrypt, verify, send = (
        h.db.app_pool.connection,
        hashlib.scrypt,
        FakeGoogle.verify,
        h.send,
    )

    def note(word: str) -> None:
        (open_now[-1] if open_now else seen).append(word)

    @contextmanager
    def recording(*args: Any, **kwargs: Any) -> Iterator[Any]:
        steps: list[str] = []
        (open_now[-1] if open_now else seen).append(steps)  # type: ignore[arg-type]
        open_now.append(steps)
        try:
            with real(*args, **kwargs) as conn:
                execute = conn.execute

                def spy(query: Any, *rest: Any, **named: Any) -> Any:
                    if found := STEP.search(str(query)):
                        steps.append(found[1] or found[2] or found[3])
                    return execute(query, *rest, **named)

                conn.execute = spy  # type: ignore[method-assign]
                try:
                    yield conn
                finally:
                    del conn.execute
        except Exception:
            steps.append("undone")
            raise
        finally:
            open_now.remove(steps)

    def slow(word: str, work: Callable[..., Any]) -> Callable[..., Any]:
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            note(word)
            return work(*args, **kwargs)

        return wrapped

    def taken() -> Trace:
        out = seen.copy()
        seen.clear()
        return out

    monkeypatch.setattr(h.db.app_pool, "connection", recording)
    monkeypatch.setattr(hashlib, "scrypt", slow("hash", scrypt))
    monkeypatch.setattr(FakeGoogle, "verify", slow("google", verify))
    monkeypatch.setattr(h, "send", slow("mail", send))
    return taken


def test_transactions_of_signing_in(h: Harness, w: World, ran: Callable[[], Trace]) -> None:  # noqa: F811
    email, locked, waiting = fresh("tx"), fresh("tx"), fresh("tx")
    h.create_user(email, "teacher")
    h.create_user(locked, "teacher", status="locked")
    h.create_user(waiting, "teacher", status="pending")
    look, session = ["login_lookup"], ["session_create"]
    ran()

    login(h, email)
    assert ran() == [look, "hash", session]
    for refused in (locked, waiting, fresh("nobody")):
        login(h, refused)
        assert ran() == [look, "hash"]

    google(h, email)
    assert ran() == ["google", look, ["google_touch"], session]
    for refused in (locked, waiting):
        google(h, refused)
        assert ran() == ["google", look]
    h.call(None, "POST", "/api/auth/google", {"credential": "bad"})
    assert ran() == ["google"]
    ticket = ticket_for(h, fresh("tx"))["ticket"]
    assert ran() == ["google", look, ["signup_ticket_create"]]

    onboard(h, sign_up(ticket, w.code, ageGroup="under_18"))
    assert ran() == ["hash"]
    onboard(h, sign_up(ticket, "NOPE2222"))
    assert ran() == ["hash", ["onboard_student", "undone"]]
    onboard(h, sign_up(ticket, w.code))
    assert ran() == ["hash", ["onboard_student"], session]
    ticket = ticket_for(h, fresh("tx"))["ticket"]
    ran()
    onboard(h, teacher_form(ticket))
    assert ran() == ["hash", ["onboard_teacher"]]

    h.call("npa_session=x", "POST", "/api/auth/logout")
    assert ran() == [["session_revoke"]]
    for cookie in (None, "npa_session="):
        h.call(cookie, "POST", "/api/auth/logout")
        assert ran() == []
    h.call(None, "GET", "/api/auth/config")
    assert ran() == []

    forgot(h, email)
    assert ran() == [["login_lookup"], ["reset_create"], "mail"]
    for refused in (email, locked, waiting, fresh("nobody")):  # `email` was mailed just now
        forgot(h, refused)
        assert ran() == [look]
    for token in (h.last_token(), "wrong"):
        reset(h, token)
        assert ran()[:2] == ["hash", ["reset_consume"]]


def test_transactions_of_a_signed_in_user(
    h: Harness,
    w: World,  # noqa: F811
    admin: str,
    ran: Callable[[], Trace],
) -> None:
    student = enrolled(h, w)[2]
    teacher = photo_user(h)
    ran()

    def call(who: str, method: str, path: str, body: Any = None) -> Trace:
        if isinstance(body, bytes):
            _raw(h, who, method, path, body)
        else:
            h.call(who, method, path, body)
        first, *rest = ran()
        assert first == ["session_identity"]
        return rest

    name = {"displayName": "N"}
    for who, role in ((student, "npa_student"), (teacher, "npa_teacher"), (admin, "npa_admin")):
        read = [role, "from users"]
        assert call(who, "GET", "/api/me") == [read]
        assert call(who, "PATCH", "/api/me", name) == [[role, "update_profile", "from users"]]
        assert call(who, "PUT", "/api/me/photo", JPEG) == [[role, "set_photo"], read]
        assert call(who, "PUT", "/api/me/photo", b"no") == []
        assert call(who, "GET", "/api/me/photo") == [[role, "my_photo"]]
        if role == "npa_admin":
            continue
        setup = [role, "complete_setup", "from users"]
        assert call(who, "POST", "/api/me/setup", STUDENT) == [setup]
        assert call(who, "GET", "/api/consents") == [[role, "from consents"]]
        decision = {"purpose": "ai_processing", "granted": True}
        assert call(who, "POST", "/api/consents", decision) == [[role, "insert into consents"]]
    assert call(student, "POST", "/api/me/setup", {"displayName": "N", "age": 20}) == []

    url = "/api/admin/teachers"
    record = "insert into audit_log"
    assert call(admin, "GET", url) == [["npa_admin", "from users"]]
    body = {"email": fresh("tx"), "displayName": "N"}
    create = ["npa_admin", "admin_create_teacher"]
    assert call(admin, "POST", url, body) == ["hash", [*create, record], ["reset_create"], "mail"]
    assert call(admin, "POST", url, body) == ["hash", [*create, "undone"]]
    uid = h.create_user(fresh("tx"), "teacher")
    look = ["npa_admin", "from users"]
    assert call(admin, "POST", f"{url}/{uid}/lock") == [[*look, "update users", record]]
    assert call(admin, "POST", f"{url}/{uid}/lock") == [look]
    assert call(admin, "POST", f"{url}/{uid}/unlock") == [[*look, "update users", record]]
    assert call(admin, "POST", f"{url}/{NO_ID}/unlock") == [[*look, "undone"]]
    # approve is left out on purpose: its transactions are what #107 changes.


# ---- Unexpected database errors, and the log ----


def test_an_error_name_from_an_unexpected_place_stays_a_500(h: Harness, admin: str, crashing: None) -> None:
    """`not_found` is a name the API knows. Raised where no such error is expected, it is a fault."""
    email = fresh("raise")
    uid = h.create_user(email, "teacher")
    h.create_user(not_mailed_yet := fresh("raise"), "teacher")
    cookie = h.login(email)
    forgot(h, email)
    token = h.last_token()
    h.owner_rows(
        "create function raise_not_found() returns trigger language plpgsql as "
        "$$ begin raise exception 'not_found'; end $$"
    )
    setup = {"displayName": "N", "age": 30}
    decision = {"purpose": "ai_processing", "granted": True}
    teacher = {"email": fresh("raise"), "displayName": "N"}
    calls: dict[str, list[Callable[[], Any]]] = {
        "update on users": [
            lambda: google(h, email),
            lambda: reset(h, token),
            lambda: h.call(cookie, "PATCH", "/api/me", {"displayName": "N"}),
            lambda: h.call(cookie, "POST", "/api/me/setup", setup),
            lambda: h.call(admin, "POST", f"/api/admin/teachers/{uid}/lock"),
        ],
        "insert on user_photos": [
            lambda: h.call(cookie, "GET", "/api/me") and _raw(h, cookie, "PUT", "/api/me/photo", JPEG)
        ],
        "insert on sessions": [lambda: login(h, email), lambda: google(h, email)],
        "update on sessions": [lambda: h.call(cookie, "POST", "/api/auth/logout")],
        "insert on password_resets": [lambda: forgot(h, not_mailed_yet)],
        "insert on signup_tickets": [lambda: google(h, fresh("raise"))],
        "insert on consents": [lambda: h.call(cookie, "POST", "/api/consents", decision)],
        "insert on audit_log": [
            lambda: h.call(admin, "POST", f"/api/admin/teachers/{uid}/lock"),
            lambda: h.call(admin, "POST", "/api/admin/teachers", teacher),
        ],
    }
    for event, requests in calls.items():
        table = event.split()[-1]
        h.owner_rows(f"create trigger fail before {event} for each row execute function raise_not_found()")
        try:
            for number, request in enumerate(requests):
                res = request()
                status = res.status if isinstance(res, Result) else res.status_code
                body = res.json if isinstance(res, Result) else res.json()
                assert (status, body) == error(500, "internal_error"), f"{event}, call {number}"
        finally:
            h.owner_rows(f"drop trigger fail on {table}")
    assert status_of(h, email) == "active"


def test_the_log_never_holds_a_password_a_token_or_a_mail(
    h: Harness,
    w: World,  # noqa: F811
    admin: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    email = fresh("quiet")
    h.create_user(email, "teacher")
    wrong = "a-wrong-password"
    login(h, email, wrong)
    cookie = h.login(email)
    credentials = [f"ok:{email}:G", "bad-google-token"]
    for credential in credentials:
        h.call(None, "POST", "/api/auth/google", {"credential": credential})
    ticket = ticket_for(h, fresh("quiet"))["ticket"]
    onboard(h, sign_up(ticket, "NOPE2222"))
    onboard(h, sign_up(ticket, w.code))
    forgot(h, email)
    token = h.last_token()
    reset(h, token)
    tried = failing_mail(h, monkeypatch)
    with h.later(hours=1):
        forgot(h, email)
    create_teacher(h, admin, fresh("quiet"))
    h.call(cookie, "POST", "/api/auth/logout")
    assert "Could not send password link" in caplog.text
    assert len(tried) == 2
    links = [mail.text.split("token=")[1] for mail in tried]
    secrets = [PASSWORD, NEW_PASSWORD, wrong, *credentials, ticket, token, *links, cookie.split("=")[1]]
    for secret in [*secrets, email, "scrypt$"]:
        assert secret not in caplog.text, secret


def test_the_development_mailer_writes_the_mail_to_the_log(caplog: pytest.LogCaptureFixture) -> None:
    ConsoleMailer().send(Mail("a@test.local", "Subject", "Text"))
    [record] = caplog.records
    assert (record.name, record.levelname) == ("npa.mail", "WARNING")
    assert record.getMessage() == "[mail] to=a@test.local subject=Subject\nText"


def forgot_and_create(h: Harness, monkeypatch: pytest.MonkeyPatch, env: str | None) -> tuple[Any, ...]:
    """The real server under this APP_ENV: a reset for a known and an unknown email, then a new teacher."""
    known, admin = fresh("mailoff"), fresh("mailadmin")
    h.create_user(known, "teacher")
    h.create_user(admin, "admin")
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    if env is not None:
        monkeypatch.setenv("APP_ENV", env)
    monkeypatch.setenv("DATABASE_URL", url_for(h.db.name, "npa_app"))
    with TestClient(create_app()) as client:
        asked = [client.post("/api/auth/forgot", json={"email": e}) for e in (known, fresh("nobody"))]
        cookie = client.post("/api/auth/login", json={"email": admin, "password": PASSWORD}).headers[
            "set-cookie"
        ]
        body = {"email": fresh("mailnew"), "displayName": "Lan"}
        headers = {"Cookie": cookie.split(";")[0], "Origin": "http://testserver"}
        made = client.post("/api/admin/teachers", json=body, headers=headers)
    return known, body["email"], [(r.status_code, r.content) for r in asked], made


@pytest.mark.parametrize("env", ["production", "Production", "prod", "developement"])
def test_without_a_mail_provider_no_link_is_logged_or_said_to_be_sent(
    h: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, env: str
) -> None:
    caplog.set_level(logging.DEBUG)
    known, created, asked, made = forgot_and_create(h, monkeypatch, env)
    # The same answer for both, so it does not tell which address has an account.
    assert asked == [(503, b'{"error":"mail_unavailable"}')] * 2
    assert (made.status_code, made.json()["activationSent"]) == (201, False)
    for secret in ("token=", "reset-password", known, created):
        assert secret not in caplog.text, secret
    assert "password links are not sent" in caplog.text


@pytest.mark.parametrize("env", [None, "", "development"])
def test_a_developer_finds_the_password_link_in_the_log(
    h: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, env: str | None
) -> None:
    known, created, asked, made = forgot_and_create(h, monkeypatch, env)
    assert asked == [(204, b"")] * 2
    assert (made.status_code, made.json()["activationSent"]) == (201, True)
    mails = [r.getMessage() for r in caplog.records if r.name == "npa.mail"]
    assert [m.split()[1] for m in mails] == [f"to={known}", f"to={created}"]
    assert all("/reset-password?token=" in m for m in mails)


def test_the_access_log_hides_invite_codes(caplog: pytest.LogCaptureFixture) -> None:
    quiet_http_logs()
    access = logging.getLogger("uvicorn.access")
    caplog.set_level(logging.INFO, "uvicorn.access")
    for path in ("/api/invites/ABCD2345", "/api/invites/ABCD2345/join", "/api/classes?x=1"):
        access.info('%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "GET", path, "1.1", 200)
    assert [r.getMessage() for r in caplog.records] == [
        '1.2.3.4:5 - "GET /api/invites/*** HTTP/1.1" 200',
        '1.2.3.4:5 - "GET /api/invites/***/join HTTP/1.1" 200',
        '1.2.3.4:5 - "GET /api/classes?x=1 HTTP/1.1" 200',
    ]


def test_the_admin_from_the_command_line_can_sign_in(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    email = fresh("cli")
    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setenv("ADMIN_EMAIL", f" {email.upper()} ")
    monkeypatch.setenv("ADMIN_PASSWORD", NEW_PASSWORD)
    create_admin_command()
    res = login(h, email, NEW_PASSWORD)
    assert h.call(res.headers["set-cookie"].split(";")[0], "GET", "/api/me").json["role"] == "admin"


@pytest.mark.parametrize("refused", ["taken", "constraint", "address"])
def test_a_refused_admin_is_reported_without_the_row_or_the_address(
    h: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], refused: str
) -> None:
    email = fresh("cli")
    url = h.db.url if refused != "address" else "postgres://npa_owner:zorb%zzsecret@127.0.0.1:1/npa"
    monkeypatch.setenv("DATABASE_OWNER_URL", url)
    monkeypatch.setenv("ADMIN_EMAIL", email)
    monkeypatch.setenv("ADMIN_PASSWORD", NEW_PASSWORD)
    if refused == "taken":
        h.create_user(email, "teacher")
    if refused == "constraint":
        h.owner_rows("alter table users add constraint zorb_refused check (false) not valid")
    try:
        with pytest.raises(SystemExit) as stopped:
            create_admin_command()
    finally:
        h.owner_rows("alter table users drop constraint if exists zorb_refused")
    said = str(stopped.value.code) + "".join(capsys.readouterr())
    assert {
        "taken": "UniqueViolation 23505 users_email_lower_key",
        "constraint": "CheckViolation 23514 zorb_refused",
        "address": "DATABASE_OWNER_URL",
    }[refused] in said
    for private in (email, "scrypt", "Failing row", "zorb%"):
        assert private not in said


@pytest.mark.parametrize(
    ("password", "said"), [("short-1", "từ 12 đến 200 ký tự"), (NEW_PASSWORD, "đã có tài khoản")]
)
def test_a_refused_admin_is_told_why_in_plain_words(
    h: Harness, monkeypatch: pytest.MonkeyPatch, password: str, said: str
) -> None:
    email = fresh("cli")
    before = h.create_user(email, "teacher")
    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setenv("ADMIN_EMAIL", email)
    monkeypatch.setenv("ADMIN_PASSWORD", password)
    with pytest.raises(SystemExit) as stopped:
        create_admin_command()
    assert said in str(stopped.value.code) and password not in str(stopped.value.code)
    assert h.owner_rows("select id, role from users where email = %s", (email,)) == [
        {"id": before, "role": "teacher"}
    ]


# ---- npa-password-link: for as long as the server cannot send mail ----


@pytest.fixture
def link_for(
    h: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., str]:
    """Runs the command as in the container of the API. Returns what it printed."""
    monkeypatch.setenv("DATABASE_URL", url_for(h.db.name, "npa_app"))
    monkeypatch.setenv("PUBLIC_URL", "https://app.test")
    monkeypatch.delenv("DATABASE_OWNER_URL", raising=False)
    monkeypatch.setattr(h, "now", datetime.now(UTC))  # the command has the real time

    def run(*args: str) -> str:
        capsys.readouterr()
        monkeypatch.setattr("sys.argv", ["npa-password-link", *args])
        password_link_command()
        return capsys.readouterr().out

    return run


def token_in(printed: str) -> str:
    [token] = re.findall(r"^https://app\.test/reset-password\?token=([\w-]{43})$", printed, re.MULTILINE)
    return str(token)


@pytest.mark.parametrize("role", ["teacher", "student", "admin"])
def test_the_command_prints_a_link_with_the_rules_of_a_forgotten_password(
    h: Harness, link_for: Callable[..., str], caplog: pytest.LogCaptureFixture, role: str
) -> None:
    caplog.set_level(logging.DEBUG)
    email = fresh("link")
    h.create_user(email, role, h.create_user(fresh("linkowner"), "teacher") if role == "student" else None)
    old = h.login(email)
    forgot(h, email)
    mailed = h.last_token()
    first = token_in(link_for(email))
    assert answer(reset(h, mailed)) == error(400, "invalid_token")
    token = token_in(printed := link_for(f" {email.upper()} "))
    assert "1 giờ" in printed
    assert answer(reset(h, first)) == error(400, "invalid_token")
    with h.later(minutes=61):
        assert answer(reset(h, token)) == error(400, "invalid_token")
    with h.later(minutes=59):
        assert reset(h, token).status == 204
    assert h.call(old, "GET", "/api/me").status == 401
    assert login(h, email).status == 401 and login(h, email, NEW_PASSWORD).status == 200
    assert answer(reset(h, token, "yet-another-password")) == error(400, "invalid_token")
    assert "token=" not in caplog.text and token not in caplog.text and email not in caplog.text


def test_the_command_lets_a_new_teacher_in_who_got_no_mail(h: Harness, link_for: Callable[..., str]) -> None:
    email = fresh("linknew")
    h.create_user(boss := fresh("linkadmin"), "admin")
    made = h.call(h.login(boss), "POST", "/api/admin/teachers", {"email": email, "displayName": "Lan"})
    assert made.status == 201
    assert reset(h, token_in(link_for(email))).status == 204
    assert login(h, email, NEW_PASSWORD).status == 200


@pytest.mark.parametrize(
    ("status", "said"), [(None, "không có tài khoản"), ("locked", "đang bị khóa"), ("pending", "chờ duyệt")]
)
def test_the_command_gives_no_link_without_an_active_account(
    h: Harness,
    link_for: Callable[..., str],
    capsys: pytest.CaptureFixture[str],
    status: str | None,
    said: str,
) -> None:
    email = fresh("linkno")
    if status:
        h.create_user(email, "teacher", status=status)
    before = h.owner_rows("select count(*) as n from password_resets")
    with pytest.raises(SystemExit) as stopped:
        link_for(email)
    assert said in str(stopped.value.code) and email not in str(stopped.value.code)
    assert capsys.readouterr().out == ""
    assert h.owner_rows("select count(*) as n from password_resets") == before
    assert status_of(h, email) == status


@pytest.mark.parametrize("args", [(), ("a@test.local", "b@test.local"), ("zorb-not-an-email",)])
def test_the_command_refuses_what_is_not_one_email(
    link_for: Callable[..., str], args: tuple[str, ...]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        link_for(*args)
    assert isinstance(stopped.value.code, str) and "zorb" not in stopped.value.code


def test_the_command_makes_no_link_when_its_output_is_the_log_of_a_container(
    h: Harness, link_for: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`docker compose run`: Docker keeps what the first process of a container prints."""
    h.create_user(email := fresh("linkrun"), "teacher")
    before = h.owner_rows("select count(*) as n from password_resets")
    monkeypatch.setattr("os.getpid", lambda: 1)
    with pytest.raises(SystemExit) as stopped:
        link_for(email)
    assert "docker compose exec" in str(stopped.value.code)
    assert h.owner_rows("select count(*) as n from password_resets") == before
