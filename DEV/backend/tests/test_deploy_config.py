"""What deploy/compose.yml promises, read from Compose itself. Starts no container."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

DEPLOY = Path(__file__).parents[2] / "deploy"
SECRETS = {
    "POSTGRES_PASSWORD": "a1" * 24,
    "APP_DB_PASSWORD": "b2" * 24,
    "S3_ACCESS_KEY": "c3" * 24,
    "S3_SECRET_KEY": "d4" * 24,
}
SETTINGS = {
    "SITE_ADDRESS": "localhost",
    "PUBLIC_URL": "https://localhost:8443",
    "HTTPS_PORT": "8443",
    **SECRETS,
}
LONG_RUNNING = {"db", "minio", "redis", "api", "chat", "web", "worker"}
ONE_SHOT = {"check-settings", "minio-init", "migrate"}


def has_compose() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "compose", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not has_compose(), reason="needs Docker Compose")


def config(settings: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
    command = ["docker", "compose", "--env-file", "/dev/null", "-f", str(DEPLOY / "compose.yml")]
    return subprocess.run(
        [*command, "config", "--format", "json"], env={**env, **settings}, capture_output=True, text=True
    )


@pytest.fixture(scope="module")
def compose() -> Any:
    result = config(SETTINGS)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_it_shares_no_name_with_the_development_containers(compose: Any) -> None:
    assert compose["name"] == "panxg"
    assert set(compose["services"]) == (LONG_RUNNING - {"worker"}) | ONE_SHOT
    with_worker = json.loads(config({**SETTINGS, "COMPOSE_PROFILES": "worker"}).stdout)
    assert set(with_worker["services"]) == LONG_RUNNING | ONE_SHOT
    assert {v["name"] for v in compose["volumes"].values()} == {
        "panxg_db-data", "panxg_minio-data", "panxg_caddy-data", "panxg_caddy-config"}  # fmt: skip


def test_only_the_proxy_is_open_to_other_machines(compose: Any) -> None:
    ports = {
        name: sorted((p["host_ip"], p["published"], p["target"]) for p in service.get("ports", []))
        for name, service in compose["services"].items()
    }
    assert {name: p for name, p in ports.items() if p} == {
        "db": [("127.0.0.1", "15432", 5432)],
        "minio": [("127.0.0.1", "19000", 9000)],
        "web": [("0.0.0.0", "80", 80), ("0.0.0.0", "8443", 443)],
    }


def test_a_copy_can_be_closed_to_other_machines() -> None:
    web = json.loads(config({**SETTINGS, "BIND_ADDRESS": "127.0.0.1"}).stdout)["services"]["web"]
    assert [p["host_ip"] for p in web["ports"]] == ["127.0.0.1", "127.0.0.1"]


def test_the_api_runs_in_production_as_npa_app_and_never_sees_the_owner(compose: Any) -> None:
    env = compose["services"]["api"]["environment"]
    assert env["APP_ENV"] == "production"
    assert env["DATABASE_URL"] == f"postgres://npa_app:{SECRETS['APP_DB_PASSWORD']}@db:5432/npa"
    assert "DATABASE_OWNER_URL" not in env
    assert SECRETS["POSTGRES_PASSWORD"] not in json.dumps(env)
    owners = {
        n for n, s in compose["services"].items() if "DATABASE_OWNER_URL" in (s.get("environment") or {})
    }
    assert owners == {"migrate"}


def test_app_env_cannot_be_changed_by_a_setting() -> None:
    env = json.loads(config({**SETTINGS, "APP_ENV": "development"}).stdout)["services"]["api"]["environment"]
    assert env["APP_ENV"] == "production"


def test_the_ai_switches_reach_the_api_and_are_empty_unless_set(compose: Any) -> None:
    names = ("AI_EXPLANATIONS", "AI_CHAT", "AI_REVIEW_CHAT")
    env = compose["services"]["api"]["environment"]
    assert [env[n] for n in names] == ["", "", ""]
    on = json.loads(config({**SETTINGS, **dict.fromkeys(names, "1")}).stdout)
    assert [on["services"]["api"]["environment"][n] for n in names] == ["1", "1", "1"]


def test_the_mail_settings_reach_only_the_api_and_are_empty_unless_set(compose: Any) -> None:
    names = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD")
    env = compose["services"]["api"]["environment"]
    assert [env[n] for n in names] == ["", "", "", ""]
    on = json.loads(config({**SETTINGS, **{n: f"zorb-{n}" for n in names}}).stdout)["services"]
    api = on.pop("api")
    assert [api["environment"][n] for n in names] == [f"zorb-{n}" for n in names]
    assert "zorb" not in json.dumps([on, {**api, "environment": None}])


READER = {"GEMINI_API_KEY": "zorb-key", "READER_DB_PASSWORD": "e5" * 24}


def test_the_worker_is_behind_a_profile_with_no_zero_replicas(compose: Any) -> None:
    """Compose 5.3.1 fails `up --wait` when any active service has `replicas: 0` (#365)."""
    assert "worker" not in compose["services"]
    for name, service in compose["services"].items():
        assert (service.get("deploy") or {}).get("replicas") != 0, name
    with_profile = json.loads(config(SETTINGS | READER | {"COMPOSE_PROFILES": "worker"}).stdout)["services"]
    assert "worker" in with_profile
    assert (with_profile["worker"].get("deploy") or {}).get("replicas") != 0


def test_the_worker_gets_only_what_it_needs_and_cannot_take_the_whole_server() -> None:
    extra = {"COMPOSE_PROFILES": "worker", "GROQ_API_KEY": "x", "SMTP_PASSWORD": "x"}
    services = json.loads(config(SETTINGS | READER | extra).stdout)["services"]
    worker = services["worker"]
    assert set(worker["environment"]) == {
        "DATABASE_URL", "S3_ENDPOINT", "S3_PUBLIC_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY", "S3_SECRET_KEY",
        "GEMINI_API_KEY", "GEMINI_MODEL"}  # fmt: skip
    url = f"postgres://npa_reader:{READER['READER_DB_PASSWORD']}@db:5432/npa"
    assert worker["environment"]["DATABASE_URL"] == url
    assert "ports" not in worker
    limits = worker["deploy"]["resources"]["limits"]
    assert float(limits["cpus"]) <= 0.5 and int(limits["memory"]) <= 512 * 1024 * 1024
    # The image of the API, which rollback.sh puts back: a second one would stay at the newer version.
    assert worker["image"] == "panxg-api" and "build" not in worker
    others = {name: s for name, s in services.items() if name not in ("worker", "migrate")}
    assert READER["READER_DB_PASSWORD"] not in json.dumps(others)


def test_the_drill_copy_reads_no_file() -> None:
    """Its database holds the files that waited at the time of the backup: reading them costs money."""
    [line] = re.findall(r"^unset .*$", (DEPLOY / "restore-drill.sh").read_text("utf-8"), re.MULTILINE)
    assert {"GEMINI_API_KEY", "READER_DB_PASSWORD", "COMPOSE_PROFILES"} <= set(line.split())


def test_the_drill_copy_cannot_mail_anyone() -> None:
    """It holds the addresses of real students, and takes no setting of the terminal it runs in."""
    [line] = re.findall(r"^unset .*$", (DEPLOY / "restore-drill.sh").read_text("utf-8"), re.MULTILINE)
    assert {"SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD"} <= set(line.split())


def test_the_api_waits_for_the_migrations_and_they_wait_for_the_checked_settings(compose: Any) -> None:
    def waits(name: str) -> dict[str, str]:
        return {k: v["condition"] for k, v in compose["services"][name]["depends_on"].items()}

    done = "service_completed_successfully"
    assert waits("api")["migrate"] == done
    assert waits("db") == waits("minio") == {"check-settings": done}


def test_services_come_back_by_themselves_and_their_logs_stay_small(compose: Any) -> None:
    for name, service in compose["services"].items():
        assert service["restart"] == ("unless-stopped" if name in LONG_RUNNING else "no"), name
        assert service["logging"] == {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}}
        assert ("healthcheck" in service) == (name in LONG_RUNNING - {"worker"}), name


@pytest.mark.parametrize("name", ["SITE_ADDRESS", "PUBLIC_URL", *SECRETS])
def test_a_missing_setting_stops_the_start_and_is_named(name: str) -> None:
    for missing in ({k: v for k, v in SETTINGS.items() if k != name}, {**SETTINGS, name: ""}):
        result = config(missing)
        assert result.returncode != 0
        assert name in result.stderr
        assert not any(secret in result.stderr for secret in SECRETS.values())


def test_the_example_settings_hold_no_secret() -> None:
    example = (DEPLOY / ".env.example").read_text("utf-8")
    for name in (*SECRETS, *READER, "GROQ_API_KEY", "SMTP_USER", "SMTP_PASSWORD"):
        assert re.search(rf"^{name}=$", example, re.MULTILINE), name


def test_the_example_settings_leave_every_ai_switch_off() -> None:
    for path in (DEPLOY / ".env.example", DEPLOY.parent / ".env.example"):
        for name in ("AI_EXPLANATIONS", "AI_CHAT", "AI_REVIEW_CHAT", "AI_CLASS_CHAT"):
            assert re.search(rf"^{name}=$", path.read_text("utf-8"), re.MULTILINE), (path, name)


def test_git_ignores_every_settings_file_of_a_copy() -> None:
    for name in (".env", "worker.env"):
        assert subprocess.run(["git", "check-ignore", "-q", str(DEPLOY / name)], cwd=DEPLOY).returncode == 0


def test_chat_and_redis_are_isolated_from_api_and_ephemeral(compose: Any) -> None:
    # Fault isolation: api must NOT depend on chat or redis
    api_deps = set(compose["services"]["api"]["depends_on"])
    assert "chat" not in api_deps and "redis" not in api_deps
    web_deps = set(compose["services"]["web"]["depends_on"])
    assert "chat" not in web_deps and "redis" not in web_deps

    # Redis is strictly ephemeral (128MB, no persistence, no volumes, no host ports)
    redis = compose["services"]["redis"]
    assert redis["command"] == [
        "redis-server",
        "--save",
        "",
        "--appendonly",
        "no",
        "--maxmemory",
        "128mb",
        "--maxmemory-policy",
        "allkeys-lru",
    ]
    assert "ports" not in redis and "volumes" not in redis
    assert "redis" not in (DEPLOY / "backup.sh").read_text("utf-8")

    # Chat runs as npa_app, internal port only, depends on migrate + minio-init + redis, has S3 settings
    chat = compose["services"]["chat"]
    assert "ports" not in chat
    assert chat["environment"]["DATABASE_URL"] == f"postgres://npa_app:{SECRETS['APP_DB_PASSWORD']}@db:5432/npa"
    assert chat["environment"]["PORT"] == "3001"
    assert chat["environment"]["S3_ENDPOINT"] == "http://minio:9000"
    assert chat["environment"]["S3_PUBLIC_ENDPOINT"] == SETTINGS["PUBLIC_URL"]
    assert chat["environment"]["S3_BUCKET"] == "npa-files"
    assert chat["environment"]["S3_ACCESS_KEY"] == SECRETS["S3_ACCESS_KEY"]
    assert chat["environment"]["S3_SECRET_KEY"] == SECRETS["S3_SECRET_KEY"]
    assert chat["environment"]["AI_CLASS_CHAT"] == ""
    assert chat["environment"]["GEMINI_API_KEY"] == ""
    assert chat["environment"]["GEMINI_MODEL"] == ""
    assert "DATABASE_OWNER_URL" not in chat["environment"]
    assert set(chat["depends_on"]) == {"migrate", "minio-init", "redis"}
    assert chat["depends_on"]["minio-init"]["condition"] == "service_completed_successfully"

    on = json.loads(
        config({**SETTINGS, "AI_CLASS_CHAT": "1", "GEMINI_API_KEY": "k", "GEMINI_MODEL": "m"}).stdout
    )
    chat_on = on["services"]["chat"]["environment"]
    assert chat_on["AI_CLASS_CHAT"] == "1"
    assert chat_on["GEMINI_API_KEY"] == "k"
    assert chat_on["GEMINI_MODEL"] == "m"


def test_caddyfile_routes_class_chat_before_api_without_conflicting_with_tutoring_chat() -> None:
    caddy = (DEPLOY / "Caddyfile").read_text("utf-8")
    class_chat_pos = caddy.index("handle /api/class-chat/*")
    api_pos = caddy.index("handle /api/*")
    assert class_chat_pos < api_pos
    assert "reverse_proxy chat:3001" in caddy[class_chat_pos:api_pos]
    assert "reverse_proxy api:3000" in caddy[api_pos:]


def test_dockerignore_allows_every_dockerfile_copy_source() -> None:
    allowed = {
        line[1:].rstrip("/")
        for line in (DEPLOY.parent / ".dockerignore").read_text("utf-8").splitlines()
        if line.startswith("!")
    }
    assert "backend/npa_chat" in allowed
    for dockerfile in ("api.Dockerfile", "chat.Dockerfile", "web.Dockerfile"):
        for line in (DEPLOY / dockerfile).read_text("utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] == "COPY" and not parts[1].startswith("--from="):
                for src in parts[1:-1]:
                    src = src.rstrip("/")
                    assert any(
                        src == a or src.startswith(f"{a}/") or a.startswith(f"{src}/") for a in allowed
                    ), f"{dockerfile}: {src!r} is excluded by DEV/.dockerignore"
