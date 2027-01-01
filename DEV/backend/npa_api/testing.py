"""Throwaway databases for tests. Never imported by the running API."""

import atexit
import os
import secrets
import time
from contextlib import suppress
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import psycopg

from .shared.infrastructure.db import Pool, migrate, open_pool

ADMIN_URL = os.environ.get("TEST_DATABASE_URL", "postgres://npa_owner@127.0.0.1:54329/postgres")
# Arbitrary constant: serializes cluster-wide role creation across concurrent xdist workers.
TEMPLATE_LOCK = 727402
_template_name: str | None = None


def _worker_tag() -> str:
    raw = os.environ.get("PYTEST_XDIST_WORKER", "main")
    return "".join(c for c in raw if c.isalnum()) or "main"


def url_for(database: str, user: str | None = None) -> str:
    parts = urlsplit(ADMIN_URL)
    netloc = parts.netloc
    if user:
        netloc = f"{user}@{netloc.rsplit('@', 1)[-1]}"
    return urlunsplit((parts.scheme, netloc, f"/{database}", parts.query, parts.fragment))


@dataclass
class TestDb:
    __test__ = False

    name: str
    url: str
    app_pool: Pool  # Connects as npa_app, exactly like the running API.
    owner_pool: Pool  # Connects as the owner. Only for arranging test data.

    def insert_user(
        self,
        email: str,
        role: str,
        teacher_id: UUID | None = None,
        password_hash: str = "unused",
        status: str = "active",
    ) -> UUID:
        with self.owner_pool.connection() as conn:
            row = conn.execute(
                """insert into users (email, password_hash, display_name, role, teacher_id, status)
                   values (%s, %s, %s, %s, %s, %s) returning id""",
                (email, password_hash, email.split("@")[0], role, teacher_id, status),
            ).fetchone()
        assert row is not None
        user_id: UUID = row["id"]
        return user_id

    def destroy(self) -> None:
        self.app_pool.close()
        self.owner_pool.close()
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f"drop database if exists {self.name} with (force)".encode())


def destroy_test_template() -> None:
    global _template_name
    tpl, _template_name = _template_name, None
    if tpl is not None:
        with suppress(psycopg.Error), psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f"drop database if exists {tpl} with (force)".encode())


def _ensure_template() -> str:
    global _template_name
    if _template_name is None:
        tpl = f"npa_tpl_{_worker_tag()}_{secrets.token_hex(4)}"
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute("select pg_advisory_lock(%s)", (TEMPLATE_LOCK,))
            admin.execute(f"create database {tpl}".encode())
            try:
                migrate(url_for(tpl))
            except BaseException:
                with suppress(psycopg.Error):
                    admin.execute(f"drop database if exists {tpl} with (force)".encode())
                raise
        _template_name = tpl
        atexit.register(destroy_test_template)
    return _template_name


def create_test_db() -> TestDb:
    tpl = _ensure_template()
    name = f"npa_test_{_worker_tag()}_{secrets.token_hex(6)}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        for attempt in range(5):
            try:
                admin.execute(f"create database {name} template {tpl}".encode())
                break
            except psycopg.errors.ObjectInUse:
                if attempt == 4:
                    raise
                time.sleep(0.05)
    url = url_for(name)
    return TestDb(
        name=name,
        url=url,
        app_pool=open_pool(url_for(name, "npa_app"), max_size=5),
        owner_pool=open_pool(url, max_size=2),
    )
