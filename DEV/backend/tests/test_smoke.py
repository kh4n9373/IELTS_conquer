"""deploy/smoke.sh when a check fails: its output is pasted into a public pull request (#286)."""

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
shift 3
case "$1 $4" in
  "ps "*) echo running ;;
  "exec sh") shift 3; exec "$@" ;;
  "exec python") exec "$PYTHON" - ;;
esac
"""


def smoke(folder: Path, **settings: str) -> str:
    for name, script in (("docker", DOCKER), ("curl", "#!/bin/sh\n")):
        (folder / name).write_text(script)
        (folder / name).chmod(0o755)
    env = {"PATH": f"{folder}:{os.environ['PATH']}", "PYTHON": sys.executable, **settings}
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
    [("none", "ĐẠT        Cổng"), (":15432/", "có: 15432)"), (":3000/", "có: 3000)")],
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
