"""Migrations and the per-transaction identity: the branches no feature test reaches."""

import shutil
import uuid
from pathlib import Path
from typing import Any

import pytest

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
