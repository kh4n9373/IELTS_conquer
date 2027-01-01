"""Migrations and the per-transaction identity: the branches no feature test reaches."""

import shutil
import threading
import traceback
import uuid
from pathlib import Path
from typing import Any

import pytest

from npa_api import testing
from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure import db as database
from npa_api.testing import TestDb


def test_unknown_role_never_opens_a_transaction(db: TestDb) -> None:
    role: Any = "npa_owner"
    with (
        pytest.raises(ValueError, match="Unknown role"),
        database.with_identity(db.app_pool, Identity(uuid.uuid4(), role, None)),
    ):
        raise AssertionError("the transaction opened")


def test_migrating_twice_applies_each_file_once(db: TestDb) -> None:
    def applied() -> list[Any]:
        with db.owner_pool.connection() as conn:
            return conn.execute("select name, applied_at from schema_migrations order by name").fetchall()

    before = applied()
    assert [r["name"] for r in before][0] == "0001_foundation.sql"
    database.migrate(db.url)
    assert applied() == before


ROW = "insert into marked values ('zorb-secret');"
DO = "do $$ begin raise exception using errcode = '23514', message = (select word from marked); end $$;"


@pytest.mark.parametrize(
    ("statement", "said"),
    [
        (
            "alter table marked add n int not null;",
            '23502, NotNullViolation, column "n" of relation "marked" contains null values',
        ),
        (
            "alter table marked add unique (word); insert into marked select word from marked;",
            '23505, UniqueViolation, duplicate key value violates unique constraint "marked_word_key"',
        ),
        ("select no_such_column;", '42703, UndefinedColumn, line 3, column "no_such_column" does not exist'),
        # Their first line holds the value itself.
        ("select word::int from marked;", "22P02, InvalidTextRepresentation"),
        ("select word::regclass from marked;", "42P01, UndefinedTable"),
        (DO, "23514, CheckViolation"),
        ("do $$ begin raise exception 'zorb-secret'; end $$;", "P0001, RaiseException"),
    ],
)
def test_a_failed_migration_says_why_without_the_row(
    db: TestDb, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, statement: str, said: str
) -> None:
    files = tmp_path / "migrations"
    shutil.copytree(database.MIGRATIONS_DIR, files)
    (files / "9998_marked.sql").write_text(f"create table marked (word text);\n{ROW}\n{statement}")
    monkeypatch.setattr(database, "MIGRATIONS_DIR", files)
    with pytest.raises(RuntimeError) as failed:
        database.migrate(db.url)
    assert str(failed.value) == f"Migration 9998_marked.sql failed: {said}"
    assert "zorb" not in "".join(traceback.format_exception(failed.value))
    with db.owner_pool.connection() as conn:
        assert conn.execute("select to_regclass('marked') as t").fetchone() == {"t": None}


def test_failed_migration_names_its_file_and_leaves_nothing(
    db: TestDb, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = tmp_path / "migrations"
    shutil.copytree(database.MIGRATIONS_DIR, files)
    (files / "9999_broken.sql").write_text("create table half_done (id int); select 1 / 0;")
    monkeypatch.setattr(database, "MIGRATIONS_DIR", files)
    with pytest.raises(RuntimeError, match=r"Migration 9999_broken\.sql failed"):
        database.migrate(db.url)
    with db.owner_pool.connection() as conn:
        row = conn.execute(
            """select to_regclass('half_done') as half,
                      exists (select 1 from schema_migrations where name = '9999_broken.sql') as recorded"""
        ).fetchone()
    assert row == {"half": None, "recorded": False}


def test_create_test_db_reuses_worker_template_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gwtest")
    testing.destroy_test_template()
    migrations_run = 0
    real_migrate = testing.migrate

    def counted_migrate(url: str) -> None:
        nonlocal migrations_run
        migrations_run += 1
        real_migrate(url)

    monkeypatch.setattr(testing, "migrate", counted_migrate)
    first = testing.create_test_db()
    second = testing.create_test_db()
    try:
        assert first.name.startswith("npa_test_gwtest_")
        assert second.name.startswith("npa_test_gwtest_")
        assert first.name != second.name
        assert migrations_run == 1
    finally:
        first.destroy()
        second.destroy()
        testing.destroy_test_template()
    with testing.psycopg.connect(testing.ADMIN_URL, autocommit=True) as admin:
        left = admin.execute(
            "select datname from pg_database where datname like 'npa_tpl_gwtest_%'"
        ).fetchall()
    assert left == []


def test_ensure_template_serializes_migrations_across_workers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gwlock")
    testing.destroy_test_template()
    migrated = threading.Event()
    real_migrate = testing.migrate

    def tracked_migrate(url: str) -> None:
        migrated.set()
        real_migrate(url)

    monkeypatch.setattr(testing, "migrate", tracked_migrate)
    created: list[TestDb] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            created.append(testing.create_test_db())
        except BaseException as err:
            errors.append(err)

    with testing.psycopg.connect(testing.ADMIN_URL, autocommit=True) as holder:
        holder.execute("select pg_advisory_lock(%s)", (testing.TEMPLATE_LOCK,))
        thread = threading.Thread(target=worker)
        thread.start()
        try:
            assert not migrated.wait(0.15), "migration ran while another worker held TEMPLATE_LOCK"
        finally:
            holder.execute("select pg_advisory_unlock(%s)", (testing.TEMPLATE_LOCK,))
            thread.join(timeout=15)

    try:
        assert not thread.is_alive()
        assert errors == []
        assert migrated.is_set()
        assert len(created) == 1
    finally:
        for db in created:
            db.destroy()
        testing.destroy_test_template()
