"""The scripts of deploy/ that install, update and roll back a server and fetch its backups, with stand-ins
for Docker, apt, DNS, SSH and the Internet. Git and the files are real. Each stand-in logs its call."""

import hashlib
import os
import plistlib
import re
import shutil
import signal
import stat
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

DEPLOY = Path(__file__).parents[2] / "deploy"
IP = "203.0.113.7"
SECRETS = ("POSTGRES_PASSWORD", "APP_DB_PASSWORD", "S3_ACCESS_KEY", "S3_SECRET_KEY")
MIGRATIONS = "DEV/backend/npa_api/migrations"
STAND_INS = {
    "docker": """
case "$*" in
  tag*:previous*:latest) [ -z "${IMAGES_GONE:-}" ] ;;
  "image inspect"*) [ -z "${IMAGES_GONE:-}" ] ;;
  "volume inspect"*) [ -n "${OLD_DATA:-}" ] ;;
  *" build"*) [ -z "${BUILD_FAILS:-}" ] || exit 1 ;;
  *" up "*) sleep "${UP_TAKES:-0}"; [ -z "${UP_FAILS:-}" ] || exit 1 ;;
  *psql*)
    if grep -q " build" "$CALLS"; then echo "${OPEN_AFTER_BUILD-0}"; exit; fi
    echo "${OPEN_ATTEMPTS-0}"; [ -n "${OPEN_ATTEMPTS-0}" ] ;;
esac""",
    "curl": """
case "$*" in
  *--resolve*) [ -z "${SITE_DOWN:-}" ] ;;
  *cdn-cgi/trace*) printf 'fl=1\\nip=203.0.113.7\\n' ;;
  *api.github.com*) [ -z "${CI-success}" ] || printf '  "conclusion": %s,\\n' "${CI-\\"success\\"}" ;;
esac""",
    "dig": 'case "$*" in *AAAA*) echo "${AAAA:-}" ;; *) echo "${A-203.0.113.7}" ;; esac',
    "ss": 'case "$*" in *sport*) echo "${BUSY:-}" ;; *) echo "${LISTENS:-}" ;; esac',
    "flock": '[ -z "${LOCKED:-}" ]',
    "id": "echo 0",
    "sshd": "printf 'port 2222\\n'",
    "ufw": "",
    "apt-get": "",
    "systemctl": "",
    "timedatectl": "",
    "unattended-upgrade": "",
    # The Mac and its way to the server, which is the folder $REMOTE.
    "ssh": '[ -z "${NO_SSH:-}" ] || exit 255; case "$*" in *" ls "*) ls "$REMOTE" ;; esac',
    "rsync": '[ -z "${CUT:-}" ] || exit 12; for to; do :; done; cp -R "$REMOTE/." "$to"',
    "fdesetup": 'echo "FileVault is ${FILEVAULT:-On}."',
    "osascript": "",
    "launchctl": "",
    "sleep": '[ "$1" = 60 ] || exec /bin/sleep "$1"',
}
# Scripts that need real containers: tests/e2e/test_deploy_flow.py runs them.
OWN_STAND_INS = {
    "smoke.sh": 'exit "${SMOKE:-0}"',
    "backup.sh": 'echo "backup.sh $*" >> "$CALLS"; [ -z "${BACKUP_FAILS:-}" ]',
    "restore.sh": 'echo "restore.sh $*" >> "$CALLS"; [ -z "${RESTORE_FAILS:-}" ]',
}


class Server:
    def __init__(self, folder: Path) -> None:
        self.origin, self.repo, self.calls = folder / "origin", folder / "panxg", folder / "calls"
        self.deploy = self.repo / "DEV" / "deploy"
        bin_dir = folder / "bin"
        bin_dir.mkdir()
        for name, body in STAND_INS.items():
            (bin_dir / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "$CALLS"\n{body}\n')
            (bin_dir / name).chmod(0o755)
        self.env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(folder), "CALLS": str(self.calls),
            "GIT_CONFIG_NOSYSTEM": "1", "SYSTEMD_DIR": str(folder),
        }  # fmt: skip
        private = shutil.ignore_patterns("*.env", ".previous", ".good", ".lock", "*.log")
        shutil.copytree(DEPLOY, self.origin / "DEV" / "deploy", ignore=private)
        for name, body in OWN_STAND_INS.items():
            (self.origin / "DEV" / "deploy" / name).write_text(f"#!/bin/sh\n{body}\n")
        shutil.copy(DEPLOY.parent / ".gitignore", self.origin / "DEV")
        self.git("init", "-qb", "main", at=self.origin)
        self.first = self.release("first")
        self.git("clone", "-q", str(self.origin), str(self.repo), at=folder)
        (self.deploy / ".good").write_text(self.first)  # as after an installation that passed its checks

    def git(self, *args: str, at: Path | None = None) -> str:
        who = ("-c", "user.name=t", "-c", "user.email=t@test.local")
        done = subprocess.run(
            ["git", *who, *args], cwd=at or self.repo, env=self.env, capture_output=True, text=True
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    def release(self, name: str, path: str = "DEV/app.txt") -> str:
        """A new version on GitHub."""
        (self.origin / path).parent.mkdir(parents=True, exist_ok=True)
        (self.origin / path).write_text(name)
        self.git("add", "-A", at=self.origin)
        self.git("commit", "-qm", name, at=self.origin)
        return self.git("rev-parse", "HEAD", at=self.origin)

    def run(self, script: str, *args: str, typed: str = "", **settings: str) -> tuple[int, str]:
        self.calls.write_text("")
        done = subprocess.run(
            [str(self.deploy / script), *args],
            env=self.env | settings, input=typed, capture_output=True, text=True,
        )  # fmt: skip
        return done.returncode, done.stdout + done.stderr

    def called(self, what: str) -> bool:
        return what in self.calls.read_text()

    @property
    def version(self) -> str:
        return self.git("rev-parse", "HEAD")

    @property
    def settings(self) -> dict[str, str]:
        lines = (self.deploy / ".env").read_text().splitlines()
        assert len(lines) == len({line.split("=")[0] for line in lines})
        return dict(line.split("=", 1) for line in lines)


@pytest.fixture
def server(tmp_path: Path) -> Server:
    return Server(tmp_path)


GOOGLE_ID = "123-abc.apps.googleusercontent.com"


# ---- setup.sh ----


def test_setup_makes_the_passwords_once_and_never_prints_them(server: Server) -> None:
    code, out = server.run("setup.sh", typed="https://Thi.Test.Local/\n\n")
    assert code == 0, out
    first = server.settings
    assert first["SITE_ADDRESS"] == "thi.test.local" and first["PUBLIC_URL"] == "https://thi.test.local"
    assert len({first[name] for name in SECRETS}) == 4 and all(len(first[name]) == 48 for name in SECRETS)
    assert stat.S_IMODE((server.deploy / ".env").stat().st_mode) == 0o600
    assert not any(first[name] in out + server.calls.read_text() for name in SECRETS)
    assert server.called("ufw allow 22/tcp") and server.called("ufw allow 2222/tcp")
    assert (server.deploy / ".good").read_text().strip() == server.version

    # The second time: Enter keeps the name, and the Google ID can be added.
    code, out = server.run("setup.sh", typed=f"\n{GOOGLE_ID}\n", OLD_DATA="1")
    assert code == 0, out
    assert server.settings == first | {"GOOGLE_CLIENT_ID": GOOGLE_ID}
    assert not server.called("down") and not server.called("volume rm")


@pytest.mark.parametrize(
    ("typed", "world", "said"),
    [
        ("thi.test.local\n\n", {"A": "198.51.100.9"}, f"phải trỏ về {IP}"),
        ("thi.test.local\n\n", {"A": ""}, f"phải trỏ về {IP}"),
        ("thi.test.local\n\n", {"A": f"{IP}\n198.51.100.9"}, f"phải trỏ về {IP}"),
        ("thi.test.local\n\n", {"AAAA": "2001:db8::1"}, "Xóa bản ghi AAAA"),
        ("thi.test.local\n\n", {"BUSY": 'LISTEN 0 511 *:80 users:(("apache2",pid=7))'}, "apache2"),
        ("thi.test.local\n\n", {"LOCKED": "1"}, "đang có lệnh khác"),
        ("khong phai ten mien\n\n", {}, "Tên miền không đúng"),
        ("thi.test.local\nGOCSPX-zorb\n", {}, "Client ID không đúng"),
        ("thi.test.local\n\n", {"OLD_DATA": "1"}, "mất file deploy/.env"),
    ],
)
def test_setup_stops_before_it_starts_anything(
    server: Server, typed: str, world: dict[str, str], said: str
) -> None:
    code, out = server.run("setup.sh", typed=typed, **world)
    assert code != 0 and said in out and "GOCSPX" not in out
    assert not server.called(" up ") and not server.called("ufw")
    assert not (server.deploy / ".env").exists()


def test_setup_turns_on_the_backup_of_every_night(server: Server) -> None:
    assert server.run("setup.sh", typed="thi.test.local\n\n")[0] == 0
    units = Path(server.env["SYSTEMD_DIR"])
    timer = (units / "panxg-backup.timer").read_text()
    assert "OnCalendar=*-*-* 02:30:00 Asia/Ho_Chi_Minh" in timer and "Persistent=true" in timer
    service = (units / "panxg-backup.service").read_text()
    assert f'ExecStart="{server.deploy.resolve()}/backup.sh"' in service and "Restart=on-failure" in service
    assert server.called("systemctl enable -q --now panxg-backup.timer")
    assert not server.called("restore.sh")


def test_setup_restores_a_backup_before_it_starts_the_site(server: Server, tmp_path: Path) -> None:
    (tmp_path / "20270101T193000Z").mkdir()
    args = ("setup.sh", "--restore", str(tmp_path / "20270101T193000Z"))
    code, out = server.run(*args, typed="thi.test.local\n\n", RESTORE_FAILS="1")
    assert code != 0 and "chưa khôi phục được" in out and not server.called(" up ")
    code, out = server.run(*args, typed="\n\n", OLD_DATA="1")
    assert code == 0, out
    calls = server.calls.read_text()
    assert calls.index("restore.sh") < calls.index(" up ")
    assert server.run("setup.sh", "--restore", str(tmp_path / "nothing"))[0] == 2


def test_setup_reads_past_a_warning_of_dig_and_opens_the_real_ssh_port(server: Server) -> None:
    late = ";; communications error to 1.1.1.1#53: timed out"
    listens = """LISTEN 0 4096 0.0.0.0:2424 0.0.0.0:* users:(("sshd",pid=9,fd=3),("systemd",pid=1,fd=54))
LISTEN 0 4096 127.0.0.1:6010 0.0.0.0:* users:(("sshd",pid=10,fd=7))"""
    code, out = server.run(
        "setup.sh", typed="thi.test.local\n\n", A=f"{late}\n{IP}", AAAA=late, LISTENS=listens
    )
    assert code == 0, out
    assert server.called("ufw allow 2424/tcp") and not server.called("6010")


def test_setup_asks_before_it_restarts_the_site_during_an_attempt(server: Server) -> None:
    assert server.run("setup.sh", typed="thi.test.local\n\n")[0] == 0
    code, out = server.run("setup.sh", typed="\n\n\n", OPEN_AFTER_BUILD="2")
    assert code != 0 and "2 Lượt làm" in out and not server.called(" up ")
    assert server.run("setup.sh", typed="\n\ntiep tuc\n", OPEN_AFTER_BUILD="2")[0] == 0
    assert server.called(" up ")


def test_setup_brings_a_dead_site_back_without_a_question(server: Server) -> None:
    assert server.run("setup.sh", typed="thi.test.local\n\n")[0] == 0
    code, out = server.run("setup.sh", typed="\n\n", OPEN_AFTER_BUILD="2", SITE_DOWN="1")
    assert code == 0 and server.called(" up "), out


def test_setup_starts_the_images_it_has_when_it_cannot_build(server: Server) -> None:
    typed = "thi.test.local\n\n"
    code, out = server.run("setup.sh", typed=typed, BUILD_FAILS="1", IMAGES_GONE="1")
    assert code != 0 and "không dựng được" in out and not server.called(" up ")
    code, out = server.run("setup.sh", typed=typed, BUILD_FAILS="1")
    assert code == 0 and server.called(" up ")
    assert "KHÔNG dựng lại được" in out and out.count(server.first[:7]) == 2
    # An update that lost its power during the build: the images may be of either version.
    (server.deploy / ".good").write_text("0" * 40)
    code, _ = server.run("setup.sh", typed=typed, BUILD_FAILS="1")
    assert code != 0 and not server.called(" up ")


def test_only_the_owner_reads_the_kept_result_and_an_old_one_is_not_shown(server: Server) -> None:
    log = server.deploy / "last-run.log"
    log.write_text("XONG from long ago\n")
    log.chmod(0o644)
    code, out = server.run("setup.sh", typed="thi.test.local\n\n")
    assert code == 0 and "long ago" not in out + log.read_text()
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    assert server.called("--filter label=com.docker.compose.project=panxg --filter name=")


def test_a_refused_script_names_the_one_that_has_the_lock(server: Server) -> None:
    assert server.run("setup.sh", typed="thi.test.local\n\n")[0] == 0
    code, out = server.run("update.sh", LOCKED="1")
    assert code != 0 and re.search(r"deploy/setup\.sh.*kill \d+", out, re.DOTALL)


# ---- update.sh ----


def test_update_builds_the_newest_version_before_it_replaces_the_running_one(server: Server) -> None:
    new = server.release("second")
    code, out = server.run("update.sh")
    assert code == 0, out
    assert server.version == new
    assert (server.deploy / ".previous").read_text().strip() == server.first
    calls = server.calls.read_text()
    assert calls.index(" build") < calls.index(f"backup.sh {server.first}") < calls.index(" up ")
    assert not server.git("status", "--porcelain")

    code, out = server.run("update.sh")
    assert code == 0 and "bản mới nhất" in out and not server.called(" up ")
    assert (server.deploy / ".previous").read_text().strip() == server.first


@pytest.mark.parametrize(
    ("world", "said"),
    [
        ({"BUILD_FAILS": "1"}, "Bản đang chạy giữ nguyên"),
        ({"BACKUP_FAILS": "1"}, "chưa sao lưu được"),
        ({"OPEN_ATTEMPTS": "3"}, "3 Lượt làm"),
        ({"OPEN_AFTER_BUILD": "2"}, "2 Lượt làm"),
        ({"OPEN_ATTEMPTS": ""}, "Không đếm được"),
        ({"CI": '"failure"'}, "failure"),
        ({"LOCKED": "1"}, "đang có lệnh khác"),
        ({"CI": "null"}, "chưa kiểm tra xong"),
        ({"CI": ""}, "chưa kiểm tra xong"),
    ],
)
def test_update_that_stops_leaves_the_old_version(server: Server, world: dict[str, str], said: str) -> None:
    server.release("second")
    code, out = server.run("update.sh", **world)
    assert code != 0 and said in out
    assert server.version == server.first and not server.called(" up ")
    calls = server.calls.read_text()
    assert (" build" in calls) == ("docker tag panxg-api:running panxg-api:latest" in calls)
    assert not (server.deploy / ".previous").exists()


def test_update_goes_on_with_open_attempts_only_when_forced(server: Server) -> None:
    new = server.release("second")
    assert server.run("update.sh", "--fast")[0] != 0 and server.version == server.first
    assert server.run("update.sh", "--force", OPEN_ATTEMPTS="3")[0] == 0 and server.version == new


@pytest.mark.parametrize("world", [{"UP_FAILS": "1"}, {"SMOKE": "1"}])
def test_an_unhealthy_new_version_prints_the_way_back(server: Server, world: dict[str, str]) -> None:
    server.release("second")
    code, out = server.run("update.sh", **world)
    assert code != 0 and "deploy/rollback.sh" in out
    assert server.run("rollback.sh")[0] == 0 and server.version == server.first


@pytest.mark.parametrize("last", ["bad", "good"])
@pytest.mark.parametrize("broken", [{"UP_FAILS": "1"}, {"SMOKE": "1"}])
def test_after_a_bad_version_the_way_back_still_leads_to_a_good_one(
    server: Server, last: str, broken: dict[str, str]
) -> None:
    good = server.release("good")
    assert server.run("update.sh")[0] == 0
    server.release("bad")
    assert server.run("update.sh", **broken)[0] != 0
    server.release("next")
    code, _ = server.run("update.sh", "--force", **(broken if last == "bad" else {}))
    assert (code == 0) == (last == "good")
    assert not server.called("docker tag panxg-api:running panxg-api:previous")
    assert server.run("rollback.sh")[0] == 0 and server.version == good


def test_no_way_back_is_promised_when_no_version_ever_passed(server: Server) -> None:
    (server.deploy / ".good").unlink()
    server.release("bad")
    code, out = server.run("update.sh", "--force", UP_FAILS="1")
    assert code != 0 and "rollback.sh" not in out
    assert "Chưa có bản trước" in server.run("rollback.sh")[1]


@pytest.mark.parametrize("script", ["setup.sh", "update.sh", "rollback.sh"])
@pytest.mark.parametrize("sent", [signal.SIGHUP, signal.SIGINT, signal.SIGKILL])
def test_a_swap_that_lost_its_terminal_goes_on_and_keeps_its_result(
    server: Server, script: str, sent: signal.Signals
) -> None:
    want = server.release("second")
    if script != "update.sh":
        assert server.run("update.sh")[0] == 0
    if script == "rollback.sh":
        want = server.first
    server.calls.write_text("")
    terminal = subprocess.Popen(
        [str(server.deploy / script)], env=server.env | {"UP_TAKES": "2"}, start_new_session=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )  # fmt: skip
    assert terminal.stdin
    terminal.stdin.write("thi.test.local\n\n")
    terminal.stdin.flush()
    deadline = time.monotonic() + 30
    while not server.called(" up "):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    os.killpg(terminal.pid, sent)
    terminal.wait(10)
    log = server.deploy / "last-run.log"
    while "XONG" not in log.read_text():
        assert time.monotonic() < deadline, log.read_text()
        time.sleep(0.05)
    assert log.read_text().startswith(f"== {script}, ")
    assert server.version == want


# ---- rollback.sh ----


def test_rollback_goes_back_once(server: Server) -> None:
    assert "Chưa có bản trước" in server.run("rollback.sh")[1]
    server.release("second")
    server.run("update.sh")
    code, out = server.run("rollback.sh")
    assert code == 0, out
    assert server.version == server.first and server.called(" up ") and not server.called(" build")
    assert server.called("docker tag panxg-api:previous panxg-api:latest")
    code, out = server.run("rollback.sh")
    assert code != 0 and "Chưa có bản trước" in out


def test_rollback_builds_when_the_old_images_are_gone(server: Server) -> None:
    new = server.release("second")
    server.run("update.sh")
    code, out = server.run("rollback.sh", IMAGES_GONE="1", BUILD_FAILS="1")
    assert code != 0 and "giữ nguyên" in out and not server.called(" up ")
    assert server.version == new
    assert server.run("rollback.sh", IMAGES_GONE="1")[0] == 0 and server.called(" build")


def test_rollback_over_a_change_of_the_database_lists_it_and_asks(server: Server) -> None:
    new = server.release("select 1", f"{MIGRATIONS}/0099_zorb.sql")
    server.run("update.sh")
    for typed in ("\n", "khong\n", ""):
        code, out = server.run("rollback.sh", typed=typed)
        assert code != 0 and "0099_zorb.sql" in out and not server.called("docker")
        assert server.version == new
    assert server.run("rollback.sh", typed="quay lai\n")[0] == 0 and server.version == server.first


# ---- create-admin.sh ----


def test_create_admin_puts_the_password_in_no_command_line(server: Server) -> None:
    code, out = server.run("create-admin.sh", typed="ceo@test.local\nzorb password 1\nzorb password 1\n")
    assert code == 0, out
    assert server.called("npa-create-admin")
    assert "zorb" not in out + server.calls.read_text()
    code, out = server.run("create-admin.sh", typed="ceo@test.local\nzorb password 1\nzorb password 2\n")
    assert code != 0 and "không giống nhau" in out and not server.called("npa-create-admin")


# ---- pull-backup.sh, on the Mac ----


def make_backup(folder: Path, hours_ago: float) -> Path:
    """A small copy of the shape backup.sh writes."""
    at = folder / (datetime.now(UTC) - timedelta(hours=hours_ago)).strftime("%Y%m%dT%H%M%SZ")
    at.mkdir(parents=True)
    (folder / "files").mkdir(exist_ok=True)
    (folder / "files" / "zorb.pdf").write_text("invented")
    (at / "db.dump").write_text("dump")
    (at / "roles.sql").write_text("roles")
    (at / "manifest.json").write_text('{\n  "counts": {"tests" : 1, "test_assets" : 1}\n}\n')
    names = ("db.dump", "roles.sql", "manifest.json", "../files/zorb.pdf")
    sums = [f"{hashlib.sha256((at / name).read_bytes()).hexdigest()}  {name}\n" for name in names]
    (at / "SHA256SUMS").write_text("".join(sums))
    return at


@pytest.fixture
def remote(server: Server, tmp_path: Path) -> Path:
    server.env["REMOTE"] = str(tmp_path / "remote")
    return tmp_path / "remote"


def test_pull_brings_the_backups_to_the_mac(server: Server, remote: Path, tmp_path: Path) -> None:
    old, new = make_backup(remote, 30), make_backup(remote, 6)
    code, out = server.run("pull-backup.sh", "root@203.0.113.7")
    assert code == 0 and "XONG" in out and "CHÚ Ý" not in out, out
    mac = tmp_path / "PANXG-backup"
    assert {p.name for p in mac.iterdir()} == {old.name, new.name, "files"}
    assert stat.S_IMODE(mac.stat().st_mode) == 0o700
    assert not server.called("osascript") and not server.called("launchctl")
    assert "FileVault chưa bật" in server.run("pull-backup.sh", "root@203.0.113.7", FILEVAULT="Off")[1]


@pytest.mark.parametrize("mode", ["", "--daily"])
@pytest.mark.parametrize(
    ("hours", "world", "said"),
    [
        (27, {}, "CŨ HƠN 26 GIỜ"),
        (-5, {}, "ở tương lai"),
        (6, {"NO_SSH": "1"}, "không vào được"),
        (6, {"CUT": "1"}, "bị ngắt"),
        (None, {}, "chưa có bản sao lưu nào"),
    ],
)
def test_pull_says_loudly_that_the_backup_is_not_there(
    server: Server, remote: Path, hours: float | None, world: dict[str, str], said: str, mode: str
) -> None:
    if hours is None:
        make_backup(remote, 6).rename(remote / "20270101T193000Z.partial")
    else:
        make_backup(remote, hours)
    code, out = server.run("pull-backup.sh", *filter(None, [mode]), "root@203.0.113.7", **world)
    assert code != 0 and said in out and "CHƯA ĐẠT" in out and "XONG" not in out
    assert server.called("osascript") == (mode == "--daily")


def test_pull_checks_what_arrived(server: Server, remote: Path) -> None:
    (make_backup(remote, 6) / "db.dump").write_text("dum")
    code, out = server.run("pull-backup.sh", "root@203.0.113.7")
    assert code != 0 and "db.dump" in out and "bị hỏng" in out


def test_pull_refuses_a_folder_inside_a_git_repository(server: Server, remote: Path, tmp_path: Path) -> None:
    make_backup(remote, 6)
    (tmp_path / "link").symlink_to(server.repo)
    for to in (server.repo / "a" / "b", tmp_path / "link" / "a", server.repo / ".git" / "a"):
        code, out = server.run("pull-backup.sh", "root@203.0.113.7", PANXG_BACKUP=str(to))
        assert code != 0 and "nằm trong repo Git" in out
        assert not to.exists() and not server.called("ssh") and not server.called("rsync")


def test_pull_can_install_itself_for_every_day(server: Server, remote: Path, tmp_path: Path) -> None:
    make_backup(remote, 27)
    assert server.run("pull-backup.sh", "--install", "root@203.0.113.7")[0] != 0
    assert not server.called("launchctl")
    make_backup(remote, 6)
    code, out = server.run("pull-backup.sh", "--install", "root@203.0.113.7")
    assert code == 0, out
    job = plistlib.loads((tmp_path / "Library/LaunchAgents/vn.panxg.pull-backup.plist").read_bytes())
    assert job["ProgramArguments"][1:] == ["--daily", "root@203.0.113.7"]
    assert job["RunAtLoad"] and job["StartCalendarInterval"] == {"Hour": 9, "Minute": 0}
    assert server.called("launchctl bootstrap")
    # What the job runs, from its own folder.
    env = server.env | job["EnvironmentVariables"]
    done = subprocess.run(job["ProgramArguments"], env=env, capture_output=True, text=True)
    assert done.returncode == 0 and "XONG" in done.stdout


@pytest.mark.parametrize("server_name", ["", "-oProxyCommand=zorb", "root@a b", "root@$(zorb)"])
def test_pull_takes_only_a_name_of_a_server(server: Server, remote: Path, server_name: str) -> None:
    assert server.run("pull-backup.sh", server_name)[0] == 2
    assert not server.called("ssh")


# ---- HUONG_DAN.md ----


def test_no_command_for_the_mac_has_a_comment() -> None:
    """zsh, the shell of macOS, takes a typed `#` for one more argument."""
    guide = (DEPLOY / "HUONG_DAN.md").read_text("utf-8")
    where, blocks = "", []
    for part in re.finditer(r"ở (máy Mac|máy chủ)|```bash\n(.*?)```", guide, re.DOTALL | re.IGNORECASE):
        if part[1]:
            where = part[1].lower()
        elif where == "máy mac":
            blocks.append(part[2])
    assert len(blocks) >= 3 and not [b for b in blocks if "#" in b]
