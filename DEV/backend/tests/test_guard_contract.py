"""The request guard, input limits and file storage, pinned before they moved to `shared` (#119)."""

import asyncio
import re
import subprocess
import sys
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fakes import make_pdf
from fastapi import APIRouter
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError
from starlette.routing import Match

from conftest import Harness
from npa_api import worker
from npa_api.app import build_app
from npa_api.identity.api import auth
from npa_api.server import create_app
from npa_api.shared.api.http import GuardedRoute, IdentityDep, RateLimiter, access
from npa_api.shared.application import fields
from npa_api.shared.infrastructure.db import open_pool
from npa_api.shared.infrastructure.storage import S3_NAMES, create_store
from npa_api.testing import url_for

NO_ID = "00000000-0000-4000-8000-000000000001"

# Every route: roles, requests per minute, who the limit counts.
ROUTES = """
POST /api/auth/login: public, 10 per ip
GET /api/health: public
GET /api/auth/config: public
POST /api/auth/google: public, 10 per ip
POST /api/auth/logout: public
POST /api/auth/forgot: public, 10 per ip
POST /api/auth/reset: public, 10 per ip
POST /api/onboarding: public, 10 per ip
GET /api/me: student teacher admin
PATCH /api/me: student teacher admin
POST /api/me/setup: student teacher
PUT /api/me/photo: student teacher admin
GET /api/me/photo: student teacher admin
GET /api/admin/teachers: admin
POST /api/admin/teachers: admin
POST /api/admin/teachers/{id}/lock: admin
POST /api/admin/teachers/{id}/unlock: admin
POST /api/admin/teachers/{id}/approve: admin
GET /api/classes: teacher student
POST /api/classes: teacher
GET /api/classes/{id}: teacher student
PATCH /api/classes/{id}: teacher
POST /api/classes/{id}/archive: teacher admin
DELETE /api/classes/{id}/members/{studentId}: teacher
PATCH /api/classes/{id}/members/{studentId}/permissions: teacher admin
GET /api/classes/{id}/teachers: teacher student admin
POST /api/classes/{id}/teachers: teacher admin
DELETE /api/classes/{id}/teachers/{teacherId}: teacher admin
GET /api/classes/{id}/files/tree: teacher student
POST /api/classes/{id}/folders: teacher student
PATCH /api/classes/{id}/folders/{folderId}: teacher student
DELETE /api/classes/{id}/folders/{folderId}: teacher student
POST /api/classes/{id}/files: teacher student
GET /api/classes/{id}/files/{fileId}/url: teacher student
DELETE /api/classes/{id}/files/{fileId}: teacher student
PATCH /api/admin/classes/{id}/quota: admin
GET /api/classes/{id}/invites: teacher student
POST /api/classes/{id}/invites: teacher student
POST /api/invites/{id}/disable: teacher
GET /api/invites/{code}: public, 20 per ip
POST /api/invites/{code}/register: public, 20 per ip
POST /api/invites/{code}/join: student, 20 per ip
GET /api/consents: student teacher
POST /api/consents: student teacher
GET /api/tests: teacher
POST /api/tests: teacher
GET /api/tests/{id}: teacher
PATCH /api/tests/{id}: teacher
PUT /api/tests/{id}/structure: teacher
GET /api/tests/{id}/readiness: teacher
GET /api/exam-schema/v1/ai-guide.md: teacher
GET /api/exam-schema/v1/schema.json: teacher
POST /api/tests/import/validate: teacher
POST /api/tests/{id}/import: teacher
GET /api/tests/{id}/key: teacher
PUT /api/tests/{id}/key/items: teacher
POST /api/tests/{id}/key/review: teacher
POST /api/tests/{id}/key/import: teacher
POST /api/tests/{id}/key/scan: teacher
POST /api/tests/{id}/publish: teacher
POST /api/tests/{id}/archive: teacher
POST /api/tests/{id}/key/corrections: teacher
GET /api/tests/{id}/key/history: teacher
PUT /api/tests/{id}/pdf: teacher
PUT /api/tests/{id}/key-source: teacher
GET /api/tests/{id}/pdf-url: teacher
GET /api/tests/{id}/key-source-url: teacher
POST /api/tests/{id}/ocr: teacher
GET /api/assignments: teacher
POST /api/assignments: teacher
GET /api/assignments/{id}: teacher
PATCH /api/assignments/{id}: teacher
POST /api/assignments/{id}/cancel: teacher
GET /api/my/assignments: student
POST /api/my/assignments/{id}/attempts: student
POST /api/attempts/{id}/claim: student
GET /api/attempts/{id}: student
GET /api/attempts/{id}/pdf-url: student
PUT /api/attempts/{id}/answers: student
POST /api/attempts/{id}/submit: student
GET /api/assignments/{id}/stats: teacher
GET /api/attempts/{id}/result: student teacher
GET /api/attempts/{id}/review: student teacher
PUT /api/attempts/{id}/comments/{number}: teacher
DELETE /api/attempts/{id}/comments/{number}: teacher
PUT /api/attempts/{id}/causes/{number}: teacher
DELETE /api/attempts/{id}/causes/{number}: teacher
GET /api/chat/config: student
POST /api/chat: student, 20 per user
POST /api/attempts/{id}/chat: student, 10 per user
"""


def described(route: Any) -> str:
    rule = route.access_rule if isinstance(route.access_rule, str) else " ".join(route.access_rule)
    limit = f", {route.rate_limit} per {route.limit_per}" if route.rate_limit else ""
    [method] = route.methods
    return f"{method} {route.path}: {rule}{limit}"


def test_every_route_keeps_its_access_rule_and_limit(h: Harness) -> None:
    assert sorted(described(r) for r in h.app.routes) == sorted(ROUTES.strip().splitlines())


def test_no_route_hides_another(h: Harness) -> None:
    for route in h.app.routes:
        [method] = route.methods
        scope = {"type": "http", "method": method, "path": re.sub(r"{\w+}", NO_ID, route.path)}
        first = next(r for r in h.app.routes if r.matches(scope)[0] == Match.FULL)
        assert first is route, f"{method} {route.path} is answered by {first.path}"


def test_the_app_does_not_start_with_an_undeclared_route(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    undeclared = APIRoute("/api/open", lambda: None)
    monkeypatch.setattr(auth.router, "routes", [*auth.router.routes, undeclared])
    with pytest.raises(RuntimeError, match="Route /api/open must declare @access"):
        build_app(pool=h.db.app_pool, mailer=h, public_url="", secure_cookies=False)


# ---- Order of the checks: IP limit, session, role, user limit, then path and body ----


class Limited:
    """The app with its limits on, over a pool that counts the connections taken."""

    def __init__(self, h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
        self.h = h
        self.connections = 0
        # One connection: a request that kept the session lookup open could never run its handler.
        self.pool = open_pool(url_for(h.db.name, "npa_app"), max_size=1)
        self.pool.timeout = 3
        take = self.pool.connection

        def counted(*args: Any, **kwargs: Any) -> Any:
            self.connections += 1
            # Waiting for the database on the event loop would block every other request.
            with pytest.raises(RuntimeError, match="no running event loop"):
                asyncio.get_running_loop()
            return take(*args, **kwargs)

        monkeypatch.setattr(self.pool, "connection", counted)
        app = build_app(
            pool=self.pool, mailer=h, public_url="", secure_cookies=False, now=lambda: self.h.now
        )
        self.app: Any = app

    def statuses(self, times: int, cookie: str | None, method: str, url: str, **kwargs: Any) -> list[int]:
        client = TestClient(self.app, client=kwargs.pop("client", ("10.0.0.1", 5000)))
        headers = {"cookie": cookie} if cookie else {}
        return [client.request(method, url, headers=headers, **kwargs).status_code for _ in range(times)]


@pytest.fixture
def limited(h: Harness, monkeypatch: pytest.MonkeyPatch) -> Iterator[Limited]:
    app = Limited(h, monkeypatch)
    yield app
    app.pool.close()


@pytest.fixture(scope="module")
def cookies(h: Harness) -> dict[str, str]:
    teacher = h.create_user("teacher@test.local", "teacher")
    h.create_user("student@test.local", "student", teacher)
    h.create_user("admin@test.local", "admin")
    return {role: h.login(f"{role}@test.local") for role in ("teacher", "student", "admin")}


JOIN = ("POST", "/api/invites/ABCD/join")
CHAT = ("POST", "/api/chat")


def test_the_session_connection_is_returned_before_the_handler_runs(
    limited: Limited, cookies: dict[str, str]
) -> None:
    assert limited.statuses(1, cookies["teacher"], "GET", "/api/me") == [200]
    assert limited.connections == 2


def test_a_blocked_address_costs_no_session_lookup(limited: Limited, cookies: dict[str, str]) -> None:
    assert limited.statuses(20, "npa_session=forged", *JOIN) == [401] * 20
    assert limited.connections == 20
    assert limited.statuses(1, cookies["student"], *JOIN) == [429]
    assert limited.connections == 20
    assert limited.statuses(1, "npa_session=forged", *JOIN, client=("10.0.0.2", 5000)) == [401]


def test_no_cookie_costs_no_session_lookup(limited: Limited) -> None:
    assert limited.statuses(1, None, "GET", "/api/me") == [401]
    assert limited.statuses(1, "npa_session=", "GET", "/api/me") == [401]
    assert limited.connections == 0


def test_the_ip_limit_counts_the_route_not_the_url_and_each_route_alone(limited: Limited) -> None:
    urls = [f"/api/invites/CODE{n}/join" for n in range(21)]
    assert [limited.statuses(1, None, "POST", url)[0] for url in urls] == [401] * 20 + [429]
    assert limited.statuses(1, None, "GET", "/api/invites/ABCD") == [404]


def test_callers_without_an_address_share_one_limit(limited: Limited) -> None:
    assert limited.statuses(21, None, *JOIN, client=None) == [401] * 20 + [429]


def test_the_ip_limit_comes_before_the_body(limited: Limited) -> None:
    assert limited.statuses(11, None, "POST", "/api/auth/login", content="{oops") == [400] * 10 + [429]


def test_a_full_limiter_forgets_only_finished_windows() -> None:
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    limiter.MAX_KEYS = 2
    assert limiter.allow("old", "/r", 1)
    now[0] = 30
    assert limiter.allow("live", "/r", 1)
    now[0] = 60
    assert limiter.allow("new", "/r", 1)
    assert set(limiter.hits) == {("live", "/r"), ("new", "/r")}
    assert not limiter.allow("live", "/r", 1)


def test_the_role_comes_after_the_session_and_before_the_user_limit(
    limited: Limited, cookies: dict[str, str]
) -> None:
    assert limited.statuses(1, "npa_session=forged", *CHAT) == [401]
    assert limited.statuses(21, cookies["teacher"], *CHAT) == [403] * 21


def test_the_user_limit_comes_before_the_body_and_counts_failures(
    limited: Limited, cookies: dict[str, str]
) -> None:
    assert limited.statuses(21, cookies["student"], *CHAT, content="{oops") == [400] * 20 + [429]


def test_session_and_role_come_before_the_path_and_the_body(h: Harness, cookies: dict[str, str]) -> None:
    for method, url in (("PATCH", "/api/classes/not-a-uuid"), ("PATCH", f"/api/classes/{NO_ID}")):
        got = [
            h.call(cookie, method, url, ["bad"])
            for cookie in (None, "npa_session=forged", cookies["student"], cookies["teacher"])
        ]
        assert [(r.status, r.json["error"]) for r in got] == [
            (401, "unauthenticated"),
            (401, "unauthenticated"),
            (403, "forbidden"),
            (400, "invalid_input"),
        ]


def test_a_session_ends_at_its_exact_expiry(h: Harness, cookies: dict[str, str]) -> None:
    with h.later(days=14, microseconds=-1):
        assert h.call(cookies["teacher"], "GET", "/api/me").status == 200
    with h.later(days=14):
        res = h.call(cookies["teacher"], "GET", "/api/me")
    assert (res.status, res.json) == (401, {"error": "unauthenticated"})


def test_the_handler_gets_the_identity_of_the_session(
    h: Harness, cookies: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    router = APIRouter(route_class=GuardedRoute)

    @router.get("/api/test-identity")
    @access(("student", "teacher", "admin"))
    def who(identity: IdentityDep) -> list[str]:
        return [str(identity.user_id), identity.role, str(identity.teacher_id)]

    @router.get("/api/test-public-identity")
    @access("public")
    def nobody(identity: IdentityDep) -> None: ...

    monkeypatch.setattr(h.app.router, "routes", [*h.app.router.routes, *router.routes])
    ids = {r["role"]: str(r["id"]) for r in h.owner_rows("select id, role from users")}
    for role, teacher in (("student", ids["teacher"]), ("teacher", ids["teacher"]), ("admin", "None")):
        assert h.call(cookies[role], "GET", "/api/test-identity").json == [ids[role], role, teacher]
    # A public route never reads the session, so it has no identity to give.
    res = h.call(cookies["teacher"], "GET", "/api/test-public-identity")
    assert (res.status, res.json) == (401, {"error": "unauthenticated"})


# ---- Input types (the error table is pinned in test_domain_errors.py) ----


@pytest.mark.parametrize(
    ("name", "shortest", "longest", "trimmed"),
    [
        ("PasswordField", 8, 200, False),
        ("LoginPassword", 1, 200, False),
        ("TokenField", 1, 200, False),
        ("CredentialField", 1, 8192, False),
        ("NameField", 1, 120, True),
        ("PassageField", 0, 50000, False),
        ("PromptField", 0, 2000, True),
        ("CommentField", 1, 2000, True),
        ("OptionField", 1, 300, True),
        ("InviteCode", 1, 32, True),
    ],
)
def test_text_fields_keep_their_lengths(name: str, shortest: int, longest: int, trimmed: bool) -> None:
    field: TypeAdapter[str] = TypeAdapter(getattr(fields, name))
    for size in {shortest, longest}:
        assert field.validate_python("a" * size) == "a" * size
    assert field.validate_python(" " + "a" * (longest - 1)) == " " * (not trimmed) + "a" * (longest - 1)
    bad = ["a" * (longest + 1), "a" * 8 + "\x00", "a" * 8 + "\ud800"]
    for value in [*bad, "a" * (shortest - 1)] if shortest else bad:
        with pytest.raises(ValidationError):
            field.validate_python(value)


def test_email_is_trimmed_lowered_and_limited() -> None:
    field: TypeAdapter[str] = TypeAdapter(fields.EmailField)
    longest = "a" * 243 + "@test.local"
    assert field.validate_python("  A.b+c'd@Test.Local ") == "a.b+c'd@test.local"
    assert field.validate_python(longest) == longest
    for bad in ("a" + longest, "a@b", "a b@test.local", "a@test.local\x00", "a@-.c1", "@test.local"):
        with pytest.raises(ValidationError):
            field.validate_python(bad)


# ---- File storage ----

SETTINGS = {
    "S3_ENDPOINT": "http://inside.test:9000",
    "S3_PUBLIC_ENDPOINT": "https://outside.test",
    "S3_BUCKET": "exams",
    "S3_ACCESS_KEY": "the-access-key",
    "S3_SECRET_KEY": "the-secret-key",
}


def test_storage_settings_keep_their_names_and_order() -> None:
    assert S3_NAMES == tuple(SETTINGS)
    assert worker.REQUIRED == ("DATABASE_URL", *SETTINGS, "GEMINI_API_KEY")


@pytest.mark.parametrize("missing", SETTINGS)
def test_one_missing_or_empty_setting_means_no_storage(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv(missing, "")
    assert create_store() is None
    monkeypatch.delenv(missing)
    assert create_store() is None


def test_storage_reads_and_writes_inside_and_signs_for_the_outside(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    calls: list[Any] = []

    class Client:
        def __init__(self, service: str, **settings: Any) -> None:
            self.url = settings["endpoint_url"]
            keys = (settings["aws_access_key_id"], settings["aws_secret_access_key"])
            assert (service, keys) == ("s3", ("the-access-key", "the-secret-key"))

        def __getattr__(self, name: str) -> Any:
            return lambda *args, **kwargs: calls.append((self.url, name, args, kwargs))

    monkeypatch.setattr("boto3.client", Client)
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    store = create_store()
    assert store is not None
    path = tmp_path / "a.pdf"
    store.put("k", path)
    store.get("k", path)
    store.delete("k")
    store.signed_url("k", 300)
    inside, outside = SETTINGS["S3_ENDPOINT"], SETTINGS["S3_PUBLIC_ENDPOINT"]
    pdf = "application/pdf"
    params = {
        "Bucket": "exams",
        "Key": "k",
        "ResponseContentType": pdf,
        "ResponseContentDisposition": "inline",
    }
    assert calls == [
        (inside, "upload_file", (str(path), "exams", "k"), {"ExtraArgs": {"ContentType": pdf}}),
        (inside, "download_file", ("exams", "k", str(path)), {}),
        (inside, "delete_object", (), {"Bucket": "exams", "Key": "k"}),
        (outside, "generate_presigned_url", ("get_object",), {"Params": params, "ExpiresIn": 300}),
    ]


def test_the_api_starts_without_storage_and_answers_503(
    h: Harness, cookies: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = {"title": "T", "sourceType": "self_authored", "testType": "course", "durationMinutes": 60}
    test = h.call(cookies["teacher"], "POST", "/api/tests", draft).json["id"]
    headers = {"cookie": cookies["teacher"], "content-type": "application/pdf"}
    pdf: Any = {"content": make_pdf(1), "headers": headers}
    assert h.client.put(f"/api/tests/{test}/pdf", **pdf).status_code == 200
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", url_for(h.db.name, "npa_app"))
    # The real server reads the real clock, so the session must outlive today.
    h.owner_rows("update sessions set expires_at = now() + %s", (timedelta(days=1),))
    with TestClient(create_app()) as client:
        for res in (
            client.put(f"/api/tests/{test}/pdf", **pdf),
            client.get(f"/api/tests/{test}/pdf-url", headers=headers),
        ):
            assert (res.status_code, res.json()) == (503, {"error": "storage_unavailable"})


def test_starting_the_api_does_not_load_boto3() -> None:
    code = "import sys, npa_api.server; sys.exit('boto3' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
