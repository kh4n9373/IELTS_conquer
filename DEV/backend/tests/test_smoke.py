"""deploy/smoke.sh when a check fails: its output is pasted into a public pull request (#286)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SMOKE = Path(__file__).parents[2] / "deploy" / "smoke.sh"
CHECK = "API chạy production và không có mật khẩu của owner"
PASSWORD = "zorb-owner-password"
# Runs what the script asks of the api container here, with the settings of the test.
DOCKER = """#!/bin/sh
echo "PROFILE=${COMPOSE_PROFILES:-}" >> "$CALLS"
echo "$*" >> "$CALLS"
shift 3
case "$1 $4" in
  "ps running") echo "$WORKER" ;;
  "ps "*) echo running ;;
  "exec sh") shift 3; exec "$@" ;;
  "exec python") exec "$PYTHON" - ;;
esac
"""

KEY = "zorb-gemini-key"
# Python loads this by itself, so nothing here can reach the real Gemini. Its answer repeats the key.
NETWORK = """
import json, os, signal, time
import httpx

def answer(self, request):
    asked = [str(request.url), request.headers["x-goog-api-key"], request.read().decode()]
    with open(os.environ["ASKED"], "a") as file:
        file.write(json.dumps(asked) + "\\n")
    says = os.environ.get("GEMINI_SAYS", "200")
    if says == "nothing":
        time.sleep(30)
    if not says.isdigit():
        raise getattr(httpx, says)(asked[1])
    return httpx.Response(int(says), text=asked[1])

httpx.HTTPTransport.handle_request = answer
alarm = signal.alarm
signal.alarm = lambda seconds: alarm(2 if seconds <= 30 else 0)  # no test waits for the whole time
"""


def smoke(folder: Path, **settings: str) -> str:
    # systemctl: CI has one and a Mac does not, and without the backup timer the script says so.
    ok = "#!/bin/sh\n"
    fakes = {"docker": DOCKER, "curl": ok, "systemctl": ok, "sitecustomize.py": NETWORK}
    for name, script in fakes.items():
        (folder / name).write_text(script)
        (folder / name).chmod(0o755)
    env = {
        "PATH": f"{folder}:{os.environ['PATH']}", "PYTHON": sys.executable, "PYTHONPATH": str(folder),
        "CALLS": str(folder / "calls"), "ASKED": str(folder / "asked"), "WORKER": "c2",
        "GEMINI_API_KEY": KEY, **settings,
    }  # fmt: skip
    done = subprocess.run([str(SMOKE), "https://localhost:1"], env=env, capture_output=True, text=True)
    assert done.returncode == 1  # nothing answers the checks from outside
    return done.stdout + done.stderr


@pytest.mark.parametrize(
    ("settings", "result"),
    [
        ({"APP_ENV": "production"}, f"ĐẠT        {CHECK}\n"),
        ({"APP_ENV": "development"}, "có: development, mật khẩu: không có)"),
        (
            {"APP_ENV": "production", "DATABASE_OWNER_URL": f"postgres://npa_owner:{PASSWORD}@db/npa"},
            "có: production, mật khẩu: DATABASE_OWNER_URL )",
        ),
        (
            {"APP_ENV": "production", "POSTGRES_PASSWORD": PASSWORD},
            "có: production, mật khẩu: POSTGRES_PASSWORD)",
        ),
    ],
)
def test_the_password_check_names_the_setting_and_never_prints_it(
    tmp_path: Path, settings: dict[str, str], result: str
) -> None:
    out = smoke(tmp_path, **settings)
    assert PASSWORD not in out
    [line] = [line for line in out.splitlines(keepends=True) if CHECK in line]
    assert result in line


def test_an_address_that_cannot_be_read_is_not_printed(tmp_path: Path) -> None:
    out = smoke(tmp_path, DATABASE_URL=f"postgres://npa_owner:{PASSWORD}%zz@db/npa")
    assert PASSWORD not in out
    assert "khi chưa có danh tính (cần: ok, có: ProgrammingError)" in out


@pytest.mark.parametrize(
    ("open_port", "result"),
    [
        ("none", "ĐẠT        Cổng"),
        (":15432/", "có: 15432)"),
        (":3000/", "có: 3000)"),
        (":3001/", "có: 3001)"),
        (":6379/", "có: 6379)"),
    ],
)
def test_a_port_that_answers_from_outside_is_named(tmp_path: Path, open_port: str, result: str) -> None:
    answers = f"*time_connect*{open_port}*) echo 0.012 ;; *time_connect*) echo 0.000000 ;;"
    curl = f'#!/bin/sh\ncase "$*" in {answers} esac\n'
    for name, script in (("docker", "#!/bin/sh\n"), ("curl", curl)):
        (tmp_path / name).write_text(script)
        (tmp_path / name).chmod(0o755)
    done = subprocess.run(
        [str(SMOKE), "https://thi.test.local"],
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}"}, capture_output=True, text=True,
    )  # fmt: skip
    [line] = [line for line in done.stdout.splitlines() if "Cổng" in line]
    assert result in line


def asked(folder: Path) -> list[list[str]]:
    file = folder / "asked"
    return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []


@pytest.mark.parametrize(
    ("settings", "model"),
    [({"GEMINI_MODEL": ""}, "gemini-3.5-flash-lite"), ({"GEMINI_MODEL": "gemini-zorb"}, "gemini-zorb")],
)
def test_gemini_is_asked_once_with_the_key_and_the_model_of_the_worker(
    tmp_path: Path, settings: dict[str, str], model: str
) -> None:
    out = smoke(tmp_path, **settings)
    [[url, key, body]] = asked(tmp_path)
    assert url == f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    assert key == KEY
    assert json.loads(body) == {"contents": [{"role": "user", "parts": [{"text": "Reply with OK."}]}]}
    assert "exec -T worker python -" in (tmp_path / "calls").read_text()
    assert "CHÚ Ý" not in out


@pytest.mark.parametrize(
    ("says", "reason", "fix"),
    [
        ("400", "HTTP 400", "dán khóa mới"),
        ("401", "HTTP 401", "dán khóa mới"),
        ("402", "HTTP 402", "hết tiền"),
        ("403", "HTTP 403", "dán khóa mới"),
        ("404", "HTTP 404", "GEMINI_MODEL="),
        ("429", "HTTP 429", "hạn mức"),
        ("503", "HTTP 503", "chạy lại deploy/smoke.sh"),
        ("ConnectError", "ConnectError", "chạy lại deploy/smoke.sh"),
        ("nothing", "không trả lời", "chạy lại deploy/smoke.sh"),
    ],
)
def test_a_gemini_that_does_not_work_is_said_and_fails_nothing(
    tmp_path: Path, says: str, reason: str, fix: str
) -> None:
    good = smoke(tmp_path, GEMINI_MODEL="gemini-zorb")
    out = smoke(tmp_path, GEMINI_MODEL="gemini-zorb", GEMINI_SAYS=says)
    [line] = [line for line in out.splitlines() if line.startswith("CHÚ Ý")]
    assert reason in line and "gemini-zorb" in line and fix in line
    assert out.count("KHÔNG ĐẠT") == good.count("KHÔNG ĐẠT")
    assert KEY not in out + (tmp_path / "calls").read_text()


def test_gemini_is_not_asked_without_a_worker(tmp_path: Path) -> None:
    out = smoke(tmp_path, WORKER="")
    assert asked(tmp_path) == [] and "CHÚ Ý" not in out


@pytest.mark.parametrize("profiles", [{}, {"COMPOSE_PROFILES": ""}])
def test_smoke_enables_the_worker_profile_for_every_compose_call(
    tmp_path: Path, profiles: dict[str, str]
) -> None:
    smoke(tmp_path, **profiles)
    lines = (tmp_path / "calls").read_text().splitlines()
    seen = [line for line in lines if line.startswith("PROFILE=")]
    assert seen and set(seen) == {"PROFILE=worker"}
    assert any("logs --no-color" in line for line in lines)
