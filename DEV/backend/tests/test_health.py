"""GET /api/health: what Docker and the smoke test ask before they call a copy running."""

import socket
import time

import pytest

from conftest import Harness
from npa_api.shared.infrastructure.db import open_pool


def test_health_is_ok_for_anyone_when_the_database_answers(h: Harness) -> None:
    res = h.call(None, "GET", "/api/health")
    assert (res.status, res.json) == (200, {"status": "ok"})
    assert res.headers["cache-control"] == "no-store"


def test_health_is_503_within_five_seconds_and_says_nothing_more_when_the_database_is_off(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    from npa_api.app import build_app

    with socket.socket() as s:  # a port nobody listens on
        s.bind(("127.0.0.1", 0))
        closed = s.getsockname()[1]
    pool = open_pool(f"postgres://npa_app:secret-word@127.0.0.1:{closed}/npa")
    try:
        app = build_app(pool=pool, mailer=None, public_url="", secure_cookies=False)
        monkeypatch.setattr(h, "client", type(h.client)(app))
        started = time.monotonic()
        res = h.call(None, "GET", "/api/health")
        assert time.monotonic() - started < 5
        assert (res.status, res.json) == (503, {"status": "unavailable"})
    finally:
        pool.close()
