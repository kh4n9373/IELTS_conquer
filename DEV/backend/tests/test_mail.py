"""Password links by real SMTP (#317), against a server on this machine. Nothing here leaves it."""

import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from fake_smtp import APP_PASSWORD, USER, FakeSmtp, make_certificates
from fastapi.testclient import TestClient

from conftest import PASSWORD, Harness
from npa_api.app import build_app
from npa_api.cli import test_mail_command as run_test_mail
from npa_api.identity.application.ports import Mail
from npa_api.identity.infrastructure import mail as mail_module
from npa_api.identity.infrastructure.mail import MailThreads, SmtpMailer, smtp_from_env
from npa_api.server import create_app, create_mailer
from npa_api.shared.domain.errors import DomainError
from npa_api.testing import url_for

NAMES = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD")
GMAIL = dict(zip(NAMES, ("smtp.gmail.com", "587", "panxg@gmail.com", APP_PASSWORD), strict=True))
MAIL = Mail("lan@test.local", "Đặt lại mật khẩu", "Chào bạn, đây là liên kết:\nhttps://app.test/?token=zorb")
_n = count(1)


@pytest.fixture(scope="module")
def certificates(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("certificates")
    make_certificates(folder)
    return folder


@pytest.fixture(autouse=True)
def world(certificates: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake authority is the one this machine trusts, and no setting comes from outside."""
    monkeypatch.setenv("SSL_CERT_FILE", str(certificates / "ca.pem"))
    for name in (*NAMES, "GOOGLE_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)


def mailer(server: FakeSmtp) -> SmtpMailer:
    return SmtpMailer("localhost", server.port, USER, APP_PASSWORD, implicit_tls=server.tls == "implicit")


# ---- One mail ----


@pytest.mark.parametrize("tls", ["starttls", "implicit"])
def test_a_mail_arrives_in_vietnamese_over_tls(certificates: Path, tls: str) -> None:
    with FakeSmtp(certificates, tls=tls) as server:
        mailer(server).send(MAIL)
    [(sender, to, got)] = server.mails
    assert (sender, to) == (USER, MAIL.to)
    assert got["Subject"] == MAIL.subject and got["To"] == MAIL.to
    assert got["From"] == f"PANXG English <{USER}>"
    assert got["Date"] and got["Message-ID"].endswith("@test.local>")
    assert got.get_content_type() == "text/plain" and got.get_content().strip() == MAIL.text
    assert server.raw[0].isascii()  # readable for a server that takes no 8-bit mail


def test_nothing_is_said_to_a_server_without_tls(certificates: Path) -> None:
    with FakeSmtp(certificates, tls="none") as server, pytest.raises(Exception, match="STARTTLS"):
        mailer(server).send(MAIL)
    assert set(server.seen) <= {"EHLO", "QUIT"}


@pytest.mark.parametrize("tls", ["starttls", "implicit"])
@pytest.mark.parametrize("fault", ["another name", "unknown authority"])
def test_nothing_is_said_to_a_server_with_a_bad_certificate(
    certificates: Path, monkeypatch: pytest.MonkeyPatch, tls: str, fault: str
) -> None:
    if fault == "unknown authority":
        monkeypatch.delenv("SSL_CERT_FILE")
    certificate = "other.test" if fault == "another name" else "localhost"
    with FakeSmtp(certificates, tls=tls, certificate=certificate) as server:
        with pytest.raises(mail_module.ssl.SSLCertVerificationError):
            mailer(server).send(MAIL)
    assert set(server.seen) <= {"EHLO", "STARTTLS"}


@pytest.mark.parametrize("step", ["CONNECT", "EHLO", "STARTTLS", "AUTH", "MAIL", "RCPT", "DATA"])
def test_a_server_that_stops_answering_is_given_up(
    certificates: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    monkeypatch.setattr(mail_module, "STEP_SECONDS", 0.3)
    started = time.monotonic()
    with FakeSmtp(certificates, hangs=step) as server, pytest.raises(OSError):
        mailer(server).send(MAIL)
    assert time.monotonic() - started < 3 and server.mails == []


@pytest.mark.parametrize("quit_", ["refuses", "hangs"])
def test_a_mail_that_was_taken_is_sent_whatever_the_server_says_after_it(
    certificates: Path, monkeypatch: pytest.MonkeyPatch, quit_: str
) -> None:
    monkeypatch.setattr(mail_module, "STEP_SECONDS", 0.3)
    with FakeSmtp(certificates, **{quit_: "QUIT"}) as server:  # type: ignore[arg-type]
        mailer(server).send(MAIL)
    assert len(server.mails) == 1


@pytest.mark.parametrize("field", ["to", "subject"])
def test_a_line_break_cannot_add_a_header(certificates: Path, field: str) -> None:
    values = {"to": MAIL.to, "subject": MAIL.subject, "text": MAIL.text}
    values[field] += "\r\nBcc: zorb@test.local"
    with FakeSmtp(certificates) as server, pytest.raises(ValueError):
        mailer(server).send(Mail(**values))
    assert server.seen == []


# ---- Settings ----


def configure(monkeypatch: pytest.MonkeyPatch, settings: dict[str, str]) -> None:
    for name in NAMES:
        monkeypatch.setenv(name, settings.get(name, ""))


@pytest.mark.parametrize("port", ["465", "587"])
def test_the_app_password_of_gmail_works_as_it_is_shown(monkeypatch: pytest.MonkeyPatch, port: str) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    for password in ("zorb zorb zorb zorb", "zorb\u00a0zorb\u00a0zorb\u00a0zorb ", APP_PASSWORD):
        configure(monkeypatch, GMAIL | {"SMTP_PORT": port, "SMTP_PASSWORD": password})
        assert create_mailer() == SmtpMailer(
            "smtp.gmail.com", int(port), "panxg@gmail.com", APP_PASSWORD, implicit_tls=port == "465"
        )
    assert APP_PASSWORD not in repr(create_mailer())


def test_another_server_gets_the_password_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    configure(monkeypatch, GMAIL | {"SMTP_HOST": "mail.test.local", "SMTP_PASSWORD": "zorb zorb"})
    made = smtp_from_env()
    assert made is not None and made.password == "zorb zorb"


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("env", ["production", "development"])
def test_a_missing_setting_stops_the_start_and_is_named(
    monkeypatch: pytest.MonkeyPatch, name: str, env: str
) -> None:
    monkeypatch.setenv("APP_ENV", env)
    monkeypatch.setenv("DATABASE_URL", "postgres://npa_app@127.0.0.1:1/npa")
    configure(monkeypatch, GMAIL | {name: " "})
    with pytest.raises(RuntimeError) as stopped:
        create_app()
    said = str(stopped.value)
    assert f"missing: {name}." in said, said
    assert not any(value in said for value in (GMAIL["SMTP_USER"], APP_PASSWORD))


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SMTP_HOST", "https://zorb.test"),
        ("SMTP_PORT", "25"),
        ("SMTP_PORT", "zorb"),
        ("SMTP_USER", "zorb"),
        ("SMTP_USER", "zorb@test.local\nBcc: a@test.local"),
        ("SMTP_PASSWORD", "zorbđzorb"),
    ],
)
def test_a_wrong_setting_stops_the_start_and_is_named(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    configure(monkeypatch, GMAIL | {name: value})
    with pytest.raises(RuntimeError, match=name) as stopped:
        create_mailer()
    assert "zorb" not in str(stopped.value) and stopped.value.__cause__ is None


# ---- The whole API ----


def fresh(name: str) -> str:
    return f"mail-{name}{next(_n)}@test.local"


@contextmanager
def api(h: Harness, monkeypatch: pytest.MonkeyPatch, server: FakeSmtp) -> Iterator[TestClient]:
    """The real server in production, with the mail server of the test."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", url_for(h.db.name, "npa_app"))
    monkeypatch.setenv("PUBLIC_URL", "https://app.test")
    monkeypatch.setattr("npa_api.server.create_mailer", lambda: mailer(server))
    with TestClient(create_app(), base_url="https://testserver") as client:
        yield client


def forgot(client: TestClient, email: str) -> tuple[int, bytes]:
    res = client.post("/api/auth/forgot", json={"email": email})
    return res.status_code, res.content


def create_teacher(h: Harness, client: TestClient, email: str) -> dict[str, Any]:
    h.create_user(boss := fresh("admin"), "admin")
    client.post("/api/auth/login", json={"email": boss, "password": PASSWORD})
    res = client.post("/api/admin/teachers", json={"email": email, "displayName": "Lan\r\nBcc: x@test.local"})
    assert res.status_code == 201, res.content
    made: dict[str, Any] = res.json()
    return made


def wait_for(true: Callable[[], object]) -> None:
    deadline = time.monotonic() + 10
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_a_forgotten_password_and_a_new_teacher_get_a_link_that_works(
    h: Harness, monkeypatch: pytest.MonkeyPatch, certificates: Path
) -> None:
    h.create_user(known := fresh("known"), "teacher")
    with FakeSmtp(certificates) as server, api(h, monkeypatch, server) as client:
        assert forgot(client, known) == (204, b"")
        wait_for(lambda: server.mails)
        assert create_teacher(h, client, created := fresh("new"))["activationSent"] is True
        assert len(server.mails) == 2
        for (_, to, got), email, lasts in zip(
            server.mails, (known, created), ("1 giờ", "72 giờ"), strict=True
        ):
            assert to == email and got["Bcc"] is None
            text = got.get_content()
            assert "PANXG" in text and f"trong {lasts}" in text
            [token] = re.findall(r"^https://app\.test/reset-password\?token=([\w-]{43})$", text, re.MULTILINE)
            body = {"token": token, "password": "a-brand-new-password"}
            assert client.post("/api/auth/reset", json=body).status_code == 204


def test_the_answer_waits_for_no_mail_and_is_the_same_for_every_email(
    h: Harness, monkeypatch: pytest.MonkeyPatch, certificates: Path
) -> None:
    h.create_user(known := fresh("known"), "teacher")
    h.create_user(other := fresh("known"), "teacher")
    with FakeSmtp(certificates, takes=1.5) as server, api(h, monkeypatch, server) as client:
        for email in (known, fresh("nobody"), known, other, fresh("nobody")):
            started = time.monotonic()
            assert forgot(client, email) == (204, b"")
            assert time.monotonic() - started < 1
        assert server.mails == []
        wait_for(lambda: len(server.mails) == 2)
    assert {to for _, to, _ in server.mails} == {known, other}


def test_a_mail_does_not_wait_for_the_mails_of_others(
    h: Harness, monkeypatch: pytest.MonkeyPatch, certificates: Path
) -> None:
    """When it arrives would tell whether the emails asked for before it have an account (#329)."""
    others = [fresh("other") for _ in range(8)]
    for email in (*others, own := fresh("own")):
        h.create_user(email, "teacher")
    with FakeSmtp(certificates, takes=1) as server, api(h, monkeypatch, server) as client:
        for email in others:
            assert forgot(client, email) == (204, b"")
        started = time.monotonic()
        assert forgot(client, own) == (204, b"")
        wait_for(lambda: own in [to for _, to, _ in server.mails])
        assert time.monotonic() - started < 2  # one after the other: 9
        wait_for(lambda: len(server.mails) == 9)


def test_strangers_cannot_use_up_the_mails_of_the_day(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    now = datetime(2027, 1, 1, tzinfo=UTC)
    sent: list[Mail] = []

    class Inbox:
        def send(self, mail: Mail) -> None:
            sent.append(mail)

    app = build_app(
        pool=h.db.app_pool,
        mailer=Inbox(),
        public_url="https://app.test",
        secure_cookies=False,
        now=lambda: now,
        rate_limit=False,
    )
    emails = [fresh("many") for _ in range(60)]
    for email in emails:
        h.create_user(email, "teacher")
    with TestClient(app) as client:
        for _ in range(100):  # an email without an account uses up nothing
            assert forgot(client, fresh("nobody")) == (204, b"")
        for email in emails:
            assert forgot(client, email) == (204, b"")
        used = len(sent)
        assert 25 <= used <= 40
        assert forgot(client, fresh("nobody")) == (204, b"")
        [warned] = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
        assert warned.startswith("No more password links until 2027-01-01 06:00 UTC") and "@" not in warned
        assert create_teacher(h, client, fresh("new"))["activationSent"] is True
        now += timedelta(hours=5, minutes=59)
        assert forgot(client, emails[-1]) == (204, b"") and len(sent) == used + 1
        now += timedelta(minutes=1)
        assert forgot(client, emails[-1]) == (204, b"") and len(sent) == used + 2


def test_two_requests_at_once_send_one_mail(
    h: Harness, monkeypatch: pytest.MonkeyPatch, certificates: Path
) -> None:
    h.create_user(known := fresh("known"), "teacher")
    with FakeSmtp(certificates) as server:
        with api(h, monkeypatch, server) as client, ThreadPoolExecutor(8) as people:
            assert set(people.map(lambda _: forgot(client, known), range(8))) == {(204, b"")}
        assert [to for _, to, _ in server.mails] == [known]  # the stop has waited for all of them


def test_no_database_connection_is_held_while_a_mail_is_sent(
    h: Harness, monkeypatch: pytest.MonkeyPatch, certificates: Path
) -> None:
    busy = "select count(*) as n from pg_stat_activity where datname = %s and state like 'idle in trans%%'"
    with FakeSmtp(certificates, hangs="DATA") as server, api(h, monkeypatch, server) as client:
        monkeypatch.setattr(mail_module, "STEP_SECONDS", 2)
        made: list[dict[str, Any]] = []
        asking = threading.Thread(target=lambda: made.append(create_teacher(h, client, fresh("new"))))
        asking.start()
        wait_for(lambda: "DATA" in server.seen)
        assert h.owner_rows(busy, (h.db.name,)) == [{"n": 0}]
        asking.join(10)
    assert made[0]["activationSent"] is False


@pytest.mark.parametrize(
    "fault",
    [{"refuses": "AUTH"}, {"refuses": "RCPT"}, {"refuses": "DATA"}, {"tls": "none"},
     {"certificate": "other.test"}, {"hangs": "MAIL"}],
    ids=str,
)  # fmt: skip
def test_a_failed_mail_is_told_to_the_admin_and_leaves_no_secret_in_the_log(
    h: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    certificates: Path,
    fault: dict[str, str],
) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(mail_module, "STEP_SECONDS", 0.5)
    h.create_user(known := fresh("known"), "teacher")
    with FakeSmtp(certificates, **fault) as server, api(h, monkeypatch, server) as client:  # type: ignore[arg-type]
        assert forgot(client, known) == (204, b"")
        wait_for(lambda: "Could not send password link" in caplog.text)
        assert create_teacher(h, client, created := fresh("new"))["activationSent"] is False
    assert caplog.text.count("Could not send password link\n") == 2
    said = caplog.text + "".join(capfd.readouterr())
    for private in (known, created, USER, APP_PASSWORD, "token=", "5.7.", "AHBhb"):
        assert private not in said, private


def test_a_database_that_is_away_is_an_error_for_every_email(
    h: Harness, monkeypatch: pytest.MonkeyPatch, certificates: Path
) -> None:
    with FakeSmtp(certificates) as server, api(h, monkeypatch, server) as client:
        crashing = TestClient(client.app, base_url="https://testserver", raise_server_exceptions=False)
        h.owner_rows("revoke execute on function app.login_lookup(text) from npa_app")
        try:
            assert forgot(crashing, fresh("nobody"))[0] == 500
        finally:
            h.owner_rows("grant execute on function app.login_lookup(text) to npa_app")


# ---- The queue ----


def test_a_burst_is_refused_for_everyone_until_mails_are_done() -> None:
    sent: list[int] = []
    go = threading.Event()
    mails = MailThreads(most=3)
    for n in range(3):
        mails.add(lambda n=n: go.wait() and sent.append(n))
    with pytest.raises(DomainError, match="mail_unavailable"):
        mails.add(lambda: sent.append(9))
    go.set()
    mails.stop()
    assert sorted(sent) == [0, 1, 2]
    mails.add(lambda: sent.append(3))
    mails.stop()
    assert sent[3:] == [3]


def test_a_job_that_fails_does_not_stop_the_next_one(caplog: pytest.LogCaptureFixture) -> None:
    sent: list[int] = []
    mails = MailThreads()
    mails.add(lambda: 1 / 0)
    mails.add(lambda: sent.append(1))
    mails.stop()
    assert sent == [1] and "Could not send password link" in caplog.text


def test_a_stop_does_not_wait_long_and_says_how_many_links_are_lost(caplog: pytest.LogCaptureFixture) -> None:
    go = threading.Event()
    mails = MailThreads()
    mails.add(go.wait)
    mails.add(go.wait)
    started = time.monotonic()
    mails.stop(seconds=0.2)
    assert time.monotonic() - started < 2
    assert [r.getMessage() for r in caplog.records] == ["Stopped before 2 password links were sent"]
    go.set()


# ---- npa-test-mail ----


@pytest.fixture
def send_test(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def run(server: FakeSmtp | None, *args: str) -> None:
        if server:
            monkeypatch.setattr("npa_api.cli.smtp_from_env", lambda: mailer(server))
        monkeypatch.setattr("sys.argv", ["npa-test-mail", *args])
        run_test_mail()

    return run


def test_the_command_sends_one_mail(
    certificates: Path, send_test: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    with FakeSmtp(certificates) as server:
        send_test(server, " Lan@Test.Local ")
    [(_, to, got)] = server.mails
    assert to == "lan@test.local" and "PANXG" in got["Subject"]
    assert "Đã gửi" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("fault", "said"),
    [
        ({"refuses": "AUTH", "code": "535"}, "Tạo mật khẩu ứng dụng mới"),
        ({"refuses": "AUTH", "code": "454"}, "Chờ một giờ rồi thử lại"),
        ({"refuses": "RCPT"}, "từ chối"),
        ({"certificate": "other.test"}, "chứng chỉ"),
        ({"hangs": "CONNECT"}, "không trả lời"),
    ],
)
def test_the_command_says_what_is_wrong_and_no_secret(
    certificates: Path,
    monkeypatch: pytest.MonkeyPatch,
    send_test: Callable[..., None],
    fault: dict[str, str],
    said: str,
) -> None:
    monkeypatch.setattr(mail_module, "STEP_SECONDS", 0.3)
    with FakeSmtp(certificates, **fault) as server, pytest.raises(SystemExit) as stopped:  # type: ignore[arg-type]
        send_test(server, "lan@test.local")
    text = str(stopped.value.code)
    assert said in text
    assert not any(private in text for private in ("lan@", USER, APP_PASSWORD))


def test_the_command_says_when_nobody_listens(certificates: Path, send_test: Callable[..., None]) -> None:
    with FakeSmtp(certificates) as server:
        pass
    with pytest.raises(SystemExit) as stopped:
        send_test(server, "lan@test.local")
    assert "Không nối được" in str(stopped.value.code)


def test_the_command_says_when_mail_is_not_set_up(
    monkeypatch: pytest.MonkeyPatch, send_test: Callable[..., None]
) -> None:
    for settings, said in (({}, "Chưa cài"), ({"SMTP_PORT": "587"}, "SMTP_HOST, SMTP_USER, SMTP_PASSWORD")):
        configure(monkeypatch, settings)
        with pytest.raises(SystemExit) as stopped:
            send_test(None, "lan@test.local")
        assert said in str(stopped.value.code)
    with pytest.raises(SystemExit):
        send_test(None, "zorb")
