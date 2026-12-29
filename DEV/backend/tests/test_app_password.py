"""npa-migrate gives npa_app its password, so nobody has to type SQL on a server."""

import base64
import hashlib
import hmac
from collections.abc import Iterator

import pytest

from conftest import Harness
from npa_api.cli import migrate_command

ODD = "it's \"odd\" \\ %s"  # would break out of a badly quoted statement


def stored(h: Harness) -> str | None:
    [row] = h.owner_rows("select rolpassword from pg_authid where rolname = 'npa_app'")
    password: str | None = row["rolpassword"]
    return password


def matches(password: str, scram: str) -> bool:
    """RFC 5802: the stored key is the hash of HMAC(salted password, "Client Key")."""
    _, params, keys = scram.split("$")
    iterations, salt = params.split(":")
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt), int(iterations))
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    return hashlib.sha256(client_key).digest() == base64.b64decode(keys.split(":")[0])


@pytest.fixture(autouse=True)
def role_as_before(h: Harness) -> Iterator[None]:
    """Roles belong to the whole test server, not to this test's database."""
    before = stored(h)
    yield
    h.owner_rows(f"alter role npa_app password {'null' if before is None else repr(before)}")


def test_migrate_sets_the_password_of_npa_app_and_never_prints_it(
    h: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setenv("APP_DB_PASSWORD", ODD)
    migrate_command()
    scram = stored(h)
    assert scram is not None and matches(ODD, scram)
    assert "odd" not in "".join(capsys.readouterr())


def test_migrate_leaves_the_password_alone_without_the_setting(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_OWNER_URL", h.db.url)
    monkeypatch.setenv("APP_DB_PASSWORD", "")
    before = stored(h)
    migrate_command()
    assert stored(h) == before
