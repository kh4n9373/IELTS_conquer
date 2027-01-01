"""The scripts of deploy/ that install, update and roll back a server and fetch its backups, with stand-ins
for Docker, apt, DNS, SSH and the Internet. Git and the files are real. Each stand-in logs its call."""

import hashlib
import os
import plistlib
import pty
import re
import shutil
import signal
import stat
import subprocess
import time
from collections.abc import Callable, Iterator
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
  *" build"*)
    [ -z "${BUILD_FAILS:-}" ] || exit 1
    [ -z "${BUILD_TAKES:-}" ] || { sleep "$BUILD_TAKES"; echo "new images are latest" >>"$CALLS"; } ;;
  *" ps -q api") echo c1 ;;
  *" ps -q --status running worker") [ -z "${READS:-}" ] || echo c2 ;;
  *" exec -T worker python -") printf 'gemini-test\\nHTTP 200\\n' ;;
  *" exec -T api sh -c "*GEMINI_API_KEY*) [ -n "${HAS_KEY:-}" ] ;;
  *" up "*) sleep "${UP_TAKES:-0}"; [ -z "${UP_FAILS:-}" ] || exit 1 ;;
  *psql*)
    case "$*" in *"-d npa") cat >/dev/null ;; esac # SQL on stdin: read it all, as psql does
    if [ -n "${OPEN_AFTER_BACKUP:-}" ] && grep -q "^backup" "$CALLS"; then echo "$OPEN_AFTER_BACKUP"; exit; fi
    if grep -q " build" "$CALLS"; then echo "${OPEN_AFTER_BUILD-0}"; exit; fi
    echo "${OPEN_ATTEMPTS-0}"; [ -n "${OPEN_ATTEMPTS-0}" ] ;;
esac""",
    "curl": """
case "$*" in
  *--resolve*"${SERVES:-}:443:"*) [ -z "${SITE_DOWN:-}" ] ;;
  *--resolve*) exit 1 ;;
  *cdn-cgi/trace*) printf 'fl=1\\nip=203.0.113.7\\n' ;;
  *api.github.com*) [ -z "${CI-success}" ] || printf '  "conclusion": %s,\\n' "${CI-\\"success\\"}" ;;
esac""",
    "dig": 'case "$*" in *AAAA*) echo "${AAAA:-}" ;; *) echo "${A-203.0.113.7}" ;; esac',
    "ss": 'case "$*" in *sport*) echo "${BUSY:-}" ;; *) echo "${LISTENS:-}" ;; esac',
    "flock": '[ -z "${LOCKED:-}" ]',
    "id": "echo 0",
    "sshd": "printf 'port 2222\\n'",
    "ufw": """
case "$*" in
  status) echo "Status: ${UFW-active}" ;;
  "show added") printf 'Added user rules:\\n%b' "${RULES:-(None)\\n}" ;;
esac""",
    "apt-get": "",
    "systemctl": """
case "$1" in
  is-active) [ -z "${NO_TIMER:-}" ] ;;
  is-failed) [ -n "${BACKUP_BROKEN:-}" ] ;;
  daemon-reload) [ -z "${NO_SYSTEMD:-}" ] ;;
esac""",
    "timedatectl": "",
    "unattended-upgrade": "",
    # The Mac and its way to the server, which is the folder $REMOTE. The rsync is the real one.
    "ssh": '[ -z "${NO_SSH:-}" ] || exit 255; exec python3 "$HOME/bin/remote.py" "$@"',
    "sudo": '[ "$1" = -n ] && shift; exec "$@"',
    "fdesetup": 'echo "FileVault is ${FILEVAULT:-On}."',
    "osascript": "",
    "launchctl": "",
    "sleep": '[ "$1" = 60 ] || exec /bin/sleep "$1"',
}
# Runs a command as the server would. CUT_AT: the connection breaks after so many bytes of an answer of rsync.
REMOTE = """
import os, subprocess, sys
args = sys.argv[1:]
while args[0] in ("-o", "-l"):  # the rsync of Linux gives the user as `-l root`
    args = args[2:]
command = " ".join(args[1:]).replace("/var/backups/panxg", os.environ["REMOTE"])
left = int(os.environ.get("CUT_AT", "0"))
if not left or "rsync" not in command:
    os.execvp("sh", ["sh", "-c", command])
os.set_blocking(1, True)
server = subprocess.Popen(command, shell=True, stdout=subprocess.PIPE, start_new_session=True)
while left > 0 and (data := server.stdout.read1(min(left, 65536))):
    os.write(1, data)
    left -= len(data)
os.killpg(server.pid, 9)
sys.exit(255)
"""
# Scripts that need real containers: tests/e2e/test_deploy_flow.py runs them.
OWN_STAND_INS = {
    "smoke.sh": 'exit "${SMOKE:-0}"',
    "backup.sh": 'echo "backup.sh $*" >> "$CALLS"; [ -z "${BACKUP_FAILS:-}" ]',
    "restore.sh": 'echo "restore.sh $*" >> "$CALLS"; [ -z "${RESTORE_FAILS:-}" ]',
}


def stand_ins(folder: Path, tools: dict[str, str]) -> None:
    for name, body in tools.items():
        (folder / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "$CALLS"\n{body}\n')
        (folder / name).chmod(0o755)


class Server:
    def __init__(self, folder: Path) -> None:
        self.origin, self.repo, self.calls = folder / "origin", folder / "panxg", folder / "calls"
        self.deploy = self.repo / "DEV" / "deploy"
        bin_dir = folder / "bin"
        bin_dir.mkdir()
        stand_ins(bin_dir, STAND_INS)
        (bin_dir / "remote.py").write_text(REMOTE)
        self.env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(folder), "CALLS": str(self.calls),
            "GIT_CONFIG_NOSYSTEM": "1", "SYSTEMD_DIR": str(folder),
        }  # fmt: skip
        private = shutil.ignore_patterns("*.env", ".previous", ".good", ".lock", ".auto", "*.log")
        shutil.copytree(DEPLOY, self.origin / "DEV" / "deploy", ignore=private)
        for name, body in OWN_STAND_INS.items():
            (self.origin / "DEV" / "deploy" / name).write_text(f"#!/bin/sh\n{body}\n")
        shutil.copy(DEPLOY.parent / ".gitignore", self.origin / "DEV")
        self.git("init", "-qb", "main", at=self.origin)
        self.release("first", f"{MIGRATIONS}/0001_zorb.sql")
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
            env=self.env | settings, input=typed, capture_output=True, text=True, timeout=180,
        )  # fmt: skip
        return done.returncode, done.stdout + done.stderr

    def at_a_terminal(self, script: str, answers: dict[str, str]) -> tuple[int, str]:
        """Types each answer when its question is on the screen. Returns the whole screen."""
        self.calls.write_text("")
        screen, keys = pty.openpty()
        done = subprocess.Popen(
            [str(self.deploy / script)], env=self.env, stdin=keys, stdout=keys, stderr=keys,
            start_new_session=True,
        )  # fmt: skip
        os.close(keys)
        seen, waiting = b"", {"Khóa Gemini": "", **answers}
        while True:
            try:
                data = os.read(screen, 4096)
            except OSError:  # how Linux tells that the other side is closed
                data = b""
            if not data:
                break
            seen += data
            for question in [q for q in waiting if q.encode() in seen]:
                time.sleep(0.2)  # `read -s` turns the echo off just before it asks
                os.write(screen, waiting.pop(question).encode() + b"\n")
        os.close(screen)
        return done.wait(30), seen.decode()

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


MAIL = {"SMTP_HOST": "smtp.gmail.com", "SMTP_PORT": "587", "SMTP_USER": "panxg@gmail.com",
        "SMTP_PASSWORD": "zorbzorbzorbzorb"}  # fmt: skip


@pytest.mark.parametrize("space", [" ", "\u00a0"])
def test_setup_takes_the_gmail_password_unseen_and_keeps_it(server: Server, space: str) -> None:
    typed = space.join(["zorb"] * 4)
    first = {"Tên miền": "thi.test.local", "Client ID": "", "Địa chỉ Gmail": " PANXG@gmail.com ",
             "Mật khẩu ứng dụng": typed}  # fmt: skip
    code, screen = server.at_a_terminal("setup.sh", first)
    assert code == 0, screen
    settings = server.settings
    assert settings.items() >= MAIL.items()
    assert "zorb" not in screen + server.calls.read_text() + (server.deploy / "last-run.log").read_text()

    # Enter at a terminal, or two Enters from a script: everything stays.
    again = {"Tên miền": "", "Client ID": "", "Enter để giữ panxg@gmail.com": ""}
    code, screen = server.at_a_terminal("setup.sh", again)
    assert code == 0 and server.settings == settings, screen
    code, out = server.run("setup.sh", typed="\n\n")
    assert code == 0 and server.settings == settings and "Gmail" not in out, out


def test_setup_without_mail_sets_nothing(server: Server) -> None:
    answers = {"Tên miền": "thi.test.local", "Client ID": ""}
    code, screen = server.at_a_terminal("setup.sh", {**answers, "Địa chỉ Gmail": ""})
    assert code == 0 and "ứng dụng" not in screen, screen
    assert not [name for name in server.settings if name.startswith("SMTP")]


READING = {"Tên miền": "thi.test.local", "Client ID": "", "Địa chỉ Gmail": ""}


def test_setup_takes_the_gemini_key_unseen_and_keeps_it(server: Server) -> None:
    code, screen = server.at_a_terminal("setup.sh", {**READING, "Khóa Gemini": f" {GEMINI}\u00a0"})
    assert code == 0, screen
    settings = server.settings
    assert settings["GEMINI_API_KEY"] == GEMINI
    assert re.fullmatch("[0-9a-f]{48}", settings["READER_DB_PASSWORD"])
    assert settings["READER_DB_PASSWORD"] not in {settings[name] for name in SECRETS}

    def hidden(shown: str) -> bool:
        seen = shown + server.calls.read_text() + (server.deploy / "last-run.log").read_text()
        return GEMINI not in seen and settings["READER_DB_PASSWORD"] not in seen

    assert hidden(screen)
    # Enter at a terminal, or a script: everything stays.
    code, screen = server.at_a_terminal("setup.sh", {**READING, "Tên miền": ""})
    assert code == 0 and "giữ khóa đang có" in screen and hidden(screen), screen
    assert server.settings == settings
    code, out = server.run("setup.sh", typed="\n\n")
    assert code == 0 and server.settings == settings and "Gemini" not in out, out


def test_setup_without_a_gemini_key_sets_nothing_for_the_worker(server: Server) -> None:
    code, screen = server.at_a_terminal("setup.sh", READING)
    assert code == 0 and not {"GEMINI_API_KEY", "READER_DB_PASSWORD"} & set(server.settings), screen


def test_setup_makes_the_password_of_the_worker_for_a_key_that_was_there_before(server: Server) -> None:
    (server.deploy / ".env").write_text(f"GEMINI_API_KEY={GEMINI}\n")
    code, out = server.run("setup.sh", typed="thi.test.local\n\n")
    assert code == 0 and server.settings["GEMINI_API_KEY"] == GEMINI, out
    assert len(server.settings["READER_DB_PASSWORD"]) == 48


def test_setup_refuses_what_is_no_gemini_key_and_does_not_repeat_it(server: Server) -> None:
    code, screen = server.at_a_terminal("setup.sh", {**READING, "Khóa Gemini": "zorb$key'"})
    assert code != 0 and "không phải khóa Gemini" in screen and "zorb" not in screen
    assert not server.called(" up ") and not (server.deploy / ".env").exists()


@pytest.mark.parametrize(
    ("mail", "password", "said"),
    [
        ("panxg", "", "Địa chỉ Gmail không đúng"),
        ("panxg@gmail.com", "Zorb-login-password1", "không phải mật khẩu ứng dụng"),
        ("panxg@gmail.com", "", "không phải mật khẩu ứng dụng"),
    ],
)
def test_setup_refuses_a_wrong_mail_setting_and_does_not_repeat_the_password(
    server: Server, mail: str, password: str, said: str
) -> None:
    answers = {"Tên miền": "thi.test.local", "Client ID": "", "Địa chỉ Gmail": mail}
    code, screen = server.at_a_terminal("setup.sh", {**answers, "Mật khẩu ứng dụng": password})
    assert code != 0 and said in screen and "Zorb" not in screen
    assert not server.called(" up ") and not (server.deploy / ".env").exists()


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


def test_a_refused_change_of_the_domain_changes_nothing(server: Server) -> None:
    assert server.run("setup.sh", typed="thi.test.local\n\n")[0] == 0
    before = (server.deploy / ".env").read_bytes()
    world = {"OPEN_AFTER_BUILD": "2", "SERVES": "thi.test.local"}
    for typed in (f"moi.test.local\n{GOOGLE_ID}\n\n", "\n\n\n"):  # refused, then run again with Enter only
        code, out = server.run("setup.sh", typed=typed, **world)
        assert code != 0 and "2 Lượt làm" in out and not server.called(" up ")
        assert (server.deploy / ".env").read_bytes() == before
    assert server.run("setup.sh", typed="moi.test.local\n\ntiep tuc\n", **world)[0] == 0
    assert server.settings["SITE_ADDRESS"] == "moi.test.local"
    assert server.settings["PUBLIC_URL"] == "https://moi.test.local"


def test_setup_turns_the_firewall_on_only_when_told(server: Server) -> None:
    code, out = server.run("setup.sh", typed="thi.test.local\n\n\n", UFW="inactive")
    assert code == 0 and "tường lửa" in out.lower(), out
    assert not server.called("ufw allow") and not server.called("enable\n")
    # Installed now, and off by choice: no question may stand in the way of a dead site.
    code, out = server.run("setup.sh", typed="\n\n", UFW="inactive", SITE_DOWN="1")
    assert code == 0 and "Gõ" not in out and not server.called("ufw allow")

    (server.deploy / ".env").unlink()
    code, out = server.run("setup.sh", typed="thi.test.local\n\nbat\n", UFW="inactive")
    calls = server.calls.read_text()
    assert code == 0 and calls.index("ufw allow 2222/tcp") < calls.index("ufw --force enable")


@pytest.mark.parametrize(
    ("rules", "added"),
    [
        ("ufw limit 22/tcp\nufw allow 80,443/tcp\n", ["2222"]),
        ("ufw allow 8000:9000/tcp comment 'not 443 or 80'\nufw deny out 443\n", ["22", "80", "443", "2222"]),
        ("ufw deny from 192.0.2.7 to any port 443\nufw deny 443/udp\n", ["22", "80", "443", "2222"]),
        ("ufw allow 1:1000/tcp\nufw deny 443\nufw deny 2222\n", []),  # the first rule that fits wins
    ],
)
def test_setup_keeps_the_rules_of_the_firewall(server: Server, rules: str, added: list[str]) -> None:
    code, out = server.run("setup.sh", typed="thi.test.local\n\n", RULES=rules)
    assert code == 0, out
    assert re.findall(r"^ufw allow (\d+)/tcp$", server.calls.read_text(), re.MULTILINE) == added
    assert not server.called("ufw --force enable")


@pytest.mark.parametrize(
    ("rule", "ufw", "typed"),
    [
        ("ufw deny 443/tcp", "active", ""),
        ("ufw limit 80", "active", ""),
        ("ufw reject 400:500/tcp", "inactive", "bat\n"),
        ("ufw allow from 192.0.2.0/24 to any port 443 proto tcp", "active", ""),
        ("ufw deny 2222/tcp", "inactive", "bat\n"),  # turning it on would lock the owner out
    ],
)
def test_setup_stops_at_a_rule_that_blocks_the_site(server: Server, rule: str, ufw: str, typed: str) -> None:
    code, out = server.run("setup.sh", typed=f"thi.test.local\n\n{typed}", RULES=f"{rule}\n", UFW=ufw)
    assert code != 0 and rule in out and not server.called(" up ") and not (server.deploy / ".env").exists()
    assert not server.called("ufw allow") and not server.called("enable\n")


def test_setup_brings_a_dead_site_back_without_a_question(server: Server) -> None:
    assert server.run("setup.sh", typed="thi.test.local\n\n")[0] == 0
    code, out = server.run("setup.sh", typed="\n\n", SITE_DOWN="1", RULES="ufw deny 443\n")
    assert code == 0 and server.called(" up ") and "ufw deny 443" in out, out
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
    assert code != 0 and re.search(r"deploy/setup\.sh.*kill -HUP -- -\d+$", out, re.DOTALL | re.MULTILINE)
    # Nothing to stop: a group that is gone, no name yet, and numbers that `kill` takes for every program.
    for held in (f"setup.sh {2**22 - 1}\n", "", "setup.sh\n", "setup.sh 1\n", "setup.sh 0\n"):
        (server.deploy / ".lock").write_text(held)
        code, out = server.run("update.sh", LOCKED="1")
        assert code != 0 and "đang có lệnh khác" in out and "last-run.log" in out and "kill" not in out


def test_the_advice_of_a_refused_script_stops_the_whole_build(server: Server) -> None:
    server.release("second")
    server.calls.write_text("")
    for start in ([], ["bash"]):
        first = subprocess.Popen(
            [*start, str(server.deploy / "update.sh")], env=server.env | {"BUILD_TAKES": "4"},
            start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )  # fmt: skip
        deadline = time.monotonic() + 30
        while not server.called(" build"):
            assert time.monotonic() < deadline
            time.sleep(0.05)
        built = time.monotonic() + 5
        refused = subprocess.run(
            [str(server.deploy / "update.sh")], env=server.env | {"LOCKED": "1"}, stderr=subprocess.PIPE
        )
        advice = re.search(r"kill .*", refused.stderr.decode())
        assert advice and subprocess.run(["bash", "-c", advice[0]]).returncode == 0
        first.wait(10)
        assert server.version == server.first
        time.sleep(max(0, built - time.monotonic()))
        calls = server.calls.read_text()
        assert "docker tag panxg-api:running panxg-api:latest" in calls and "new images" not in calls
        server.calls.write_text("")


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
        ({"OPEN_AFTER_BACKUP": "2"}, "2 Lượt làm"),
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


@pytest.mark.parametrize("force", [(), ("--force",)])
def test_update_without_a_database_names_a_way_that_works(server: Server, force: tuple[str, ...]) -> None:
    server.release("second")
    code, out = server.run("update.sh", *force, OPEN_ATTEMPTS="", BACKUP_FAILS="1")
    assert code != 0 and "deploy/setup.sh" in out and "--force" not in out
    assert server.version == server.first and not server.called(" up ")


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
    if sent == signal.SIGHUP:  # as the message of a refused script says
        assert (server.deploy / ".lock").read_text() == f"{script} {terminal.pid}\n"
    os.killpg(terminal.pid, sent)
    terminal.wait(10)
    log = server.deploy / "last-run.log"
    while "XONG" not in log.read_text():
        assert time.monotonic() < deadline, log.read_text()
        time.sleep(0.05)
    assert log.read_text().startswith(f"== {script}, ")
    assert server.version == want


def test_update_installs_the_schedule_of_the_version_it_put_on(server: Server) -> None:
    timer = Path(server.env["SYSTEMD_DIR"]) / "panxg-backup.timer"
    lib = (DEPLOY / "lib.sh").read_text()
    server.release(lib.replace("02:30:00", "03:45:00"), "DEV/deploy/lib.sh")
    assert server.run("update.sh", SMOKE="1")[0] != 0 and not timer.exists()  # only of a version that passed
    assert server.run("rollback.sh")[0] == 0
    code, out = server.run("update.sh")
    assert code == 0 and "CHÚ Ý" not in out, out
    assert "03:45:00" in timer.read_text()
    assert server.called("systemctl enable -q --now panxg-backup.timer")


def test_update_installs_a_missing_schedule_when_there_is_no_newer_version(server: Server) -> None:
    code, out = server.run("update.sh")
    assert code == 0 and "bản mới nhất" in out and not server.called(" up ")
    assert (Path(server.env["SYSTEMD_DIR"]) / "panxg-backup.timer").exists()
    assert server.called("systemctl enable -q --now panxg-backup.timer")


def test_a_schedule_that_cannot_be_installed_is_said_and_keeps_the_new_version(server: Server) -> None:
    new = server.release("second")
    for _ in range(2):  # the second time it is the newest one
        code, out = server.run("update.sh", NO_SYSTEMD="1")
        assert code == 0 and "CHÚ Ý: chưa cài được lịch sao lưu" in out and "deploy/setup.sh" in out
    assert (server.deploy / ".good").read_text().strip() == new


def test_a_unit_that_cannot_be_written_whole_keeps_its_old_content(server: Server) -> None:
    assert server.run("update.sh")[0] == 0
    timer = Path(server.env["SYSTEMD_DIR"]) / "panxg-backup.timer"
    old = timer.read_text()
    timer.with_name("panxg-backup.timer.new").mkdir()  # as a full disk: the new content has no place
    code, out = server.run("update.sh")
    assert code == 0 and "CHÚ Ý: chưa cài được lịch" in out and timer.read_text() == old


def test_smoke_says_that_there_is_no_nightly_backup_but_does_not_fail_for_it(server: Server) -> None:
    shutil.copy(DEPLOY / "smoke.sh", server.deploy)
    code, out = server.run("smoke.sh", "https://localhost:1")
    without, said = server.run("smoke.sh", "https://localhost:1", NO_TIMER="1")
    assert "CHÚ Ý" not in out
    [line] = [line for line in said.splitlines() if line.startswith("CHÚ Ý")]
    assert "sao lưu" in line and "deploy/setup.sh" in line
    assert (without, said.count("KHÔNG ĐẠT")) == (code, out.count("KHÔNG ĐẠT"))


@pytest.mark.parametrize(
    ("world", "said"),
    [
        ({}, "thiếu GEMINI_API_KEY"),
        ({"HAS_KEY": "1"}, "logs --tail 50 worker"),
        ({"HAS_KEY": "1", "READS": "1"}, None),
    ],
)
def test_smoke_says_why_no_file_is_read_but_does_not_fail_for_it(
    server: Server, world: dict[str, str], said: str | None
) -> None:
    shutil.copy(DEPLOY / "smoke.sh", server.deploy)
    code, out = server.run("smoke.sh", "https://thi.test.local", **world)
    without, other = server.run("smoke.sh", "https://thi.test.local", HAS_KEY="1", READS="1")
    notes = [line for line in out.splitlines() if line.startswith("CHÚ Ý")]
    assert len(notes) == (1 if said else 0) and (not said or said in notes[0])
    assert (code, out.count("KHÔNG ĐẠT")) == (without, other.count("KHÔNG ĐẠT"))


def test_the_worker_finishes_its_file_while_the_site_still_runs(server: Server) -> None:
    server.release("second")
    assert server.run("update.sh")[0] == 0
    calls = server.calls.read_text()
    assert calls.index("backup.sh") < calls.index("stop worker") < calls.index(" up ")


# ---- rollback.sh ----


def test_rollback_to_a_version_without_a_worker_removes_the_container(server: Server) -> None:
    """It would go on with the newer code against the older version."""
    server.release("second")
    assert server.run("update.sh")[0] == 0 and server.run("rollback.sh")[0] == 0
    [up] = [line for line in server.calls.read_text().splitlines() if " up " in line]
    assert "--remove-orphans" in up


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


@pytest.mark.parametrize(
    ("script", "said"), [("backup.sh", "KHÔNG sao lưu"), ("auto-update.sh", "tự cập nhật")]
)
def test_rollback_says_what_the_older_version_does_not_do(server: Server, script: str, said: str) -> None:
    (server.origin / "DEV" / "deploy" / script).unlink()
    older = server.release("without it")
    newer = server.release(SOUND, f"DEV/deploy/{script}")
    server.git("fetch", "-q")
    server.git("checkout", "-q", "--detach", newer)
    (server.deploy / ".previous").write_text(older)
    code, out = server.run("rollback.sh")
    assert code == 0 and server.version == older and re.search(f"CHÚ Ý: .*{said}", out), out


def test_rollback_over_a_change_of_the_database_lists_it_and_asks(server: Server) -> None:
    new = server.release("select 1", f"{MIGRATIONS}/0099_zorb.sql")
    server.run("update.sh")
    for typed in ("\n", "khong\n", ""):
        code, out = server.run("rollback.sh", typed=typed)
        assert code != 0 and "0099_zorb.sql" in out and not server.called("docker")
        assert server.version == new
    assert server.run("rollback.sh", typed="quay lai\n")[0] == 0 and server.version == server.first


# ---- auto-update.sh ----

BROKEN, SOUND = "#!/bin/sh\nexit 1\n", "#!/bin/sh\nexit 0\n"
SMOKE = "DEV/deploy/smoke.sh"


def start_auto(server: Server, **settings: str) -> subprocess.Popen[bytes]:
    """As systemd does: in a group of its own, and without a terminal."""
    server.calls.write_text("")
    return subprocess.Popen(
        [str(server.deploy / "auto-update.sh")], env=server.env | settings, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip


def wait_for(done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 30
    while not done():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_a_merge_reaches_the_site_and_an_idle_run_does_nothing(server: Server) -> None:
    new = server.release("second")
    code, out = server.run("auto-update.sh")
    assert code == 0 and new[:7] in out and server.version == new
    assert server.called(" up ") and server.called(f"backup.sh {server.first}")

    code, out = server.run("auto-update.sh")
    assert (code, out) == (0, "")
    assert server.calls.read_text() == ""  # not GitHub's API, not Docker, not the lock


@pytest.mark.parametrize(
    ("world", "said"),
    [
        ({"CI": "null"}, "chưa kiểm tra xong"),
        ({"CI": '"failure"'}, "failure"),
        ({"OPEN_ATTEMPTS": "3"}, "3 Lượt làm"),
        ({"OPEN_AFTER_BUILD": "2"}, "2 Lượt làm"),
        ({"OPEN_ATTEMPTS": ""}, "Không đếm được"),
    ],
)
def test_an_update_that_must_wait_says_so_once_and_comes_by_itself(
    server: Server, world: dict[str, str], said: str
) -> None:
    new = server.release("second")
    code, out = server.run("auto-update.sh", **world)
    assert code == 0 and said in out and server.version == server.first and not server.called(" up ")
    assert server.run("auto-update.sh", **world) == (0, "")
    assert said in server.run("auto-update.sh", "--status")[1]
    assert server.run("auto-update.sh")[0] == 0 and server.version == new
    assert said not in server.run("auto-update.sh", "--status")[1]


def test_without_github_or_the_lock_the_next_run_tries_again(server: Server) -> None:
    new = server.release("second")
    away = server.origin.rename(server.origin.with_name("gone"))
    code, out = server.run("auto-update.sh")
    assert code == 0 and "GitHub" in out
    assert server.run("auto-update.sh") == (0, "")
    away.rename(server.origin)
    assert server.run("auto-update.sh", LOCKED="1") == (75, "")  # the unit takes 75 for a success
    assert server.version == server.first and not server.called("docker")
    assert server.run("auto-update.sh")[0] == 0 and server.version == new


def test_a_bad_version_is_rolled_back_once_and_only_a_newer_one_is_tried(server: Server) -> None:
    bad = server.release(BROKEN, SMOKE)
    code, out = server.run("auto-update.sh")
    assert code == 0 and bad[:7] in out and server.first[:7] in out
    assert server.version == server.first and (server.deploy / ".good").read_text().strip() == server.first
    assert server.run("auto-update.sh") == (0, "") and server.calls.read_text() == ""
    assert "không khỏe" in server.run("auto-update.sh", "--status")[1]

    good = server.release(SOUND, SMOKE)
    assert server.run("auto-update.sh")[0] == 0 and server.version == good


@pytest.mark.parametrize("world", [{"BUILD_FAILS": "1"}, {"BACKUP_FAILS": "1"}])
def test_a_failure_before_the_swap_rolls_nothing_back_and_rests_for_hours(
    server: Server, world: dict[str, str]
) -> None:
    new = server.release("second")
    code, out = server.run("auto-update.sh", **world)
    assert code != 0 and new[:7] in out and server.version == server.first and not server.called(" up ")
    assert not (server.deploy / ".previous").exists()
    assert server.run("auto-update.sh", **world) == (0, "") and server.calls.read_text() == ""
    rest = server.deploy / ".auto" / "wait"
    os.utime(rest, (time.time() - 4 * 3600,) * 2)
    assert server.run("auto-update.sh")[0] == 0 and server.version == new

    server.release("third")
    server.run("auto-update.sh", **world)
    newest = server.release("fourth")
    assert server.run("auto-update.sh")[0] == 0 and server.version == newest


def test_a_bad_version_that_changed_the_database_waits_for_a_person(server: Server) -> None:
    server.release("select 1", f"{MIGRATIONS}/0099_zorb.sql")
    bad = server.release(BROKEN, SMOKE)
    code, out = server.run("auto-update.sh")
    assert code != 0 and "KHÔNG" in out and "database" in out and server.version == bad
    assert server.calls.read_text().count(" up ") == 1
    assert "ĐANG DỪNG" in server.run("auto-update.sh", "--status")[1]
    fixed = server.release(SOUND, SMOKE)
    code, out = server.run("auto-update.sh")
    assert code == 0 and "chưa đạt" in out and server.version == bad and not server.called("docker")
    assert server.run("auto-update.sh") == (0, "")
    # The person decided, here for the newer version. From then on it goes by itself again.
    assert server.run("update.sh")[0] == 0 and server.version == fixed
    assert "ĐANG DỪNG" not in server.run("auto-update.sh", "--status")[1]
    last = server.release("next")
    assert server.run("auto-update.sh")[0] == 0 and server.version == last


def test_when_the_way_back_fails_too_it_says_so_and_stops(server: Server) -> None:
    server.release("second")
    code, out = server.run("auto-update.sh", UP_FAILS="1")
    assert code != 0 and "KHÔNG" in out and server.version == server.first
    server.release("third")
    assert "chưa đạt" in server.run("auto-update.sh")[1] and not server.called("docker")


def test_a_version_that_a_person_took_back_does_not_return(server: Server) -> None:
    server.release("second")
    assert server.run("auto-update.sh")[0] == 0
    assert server.run("rollback.sh")[0] == 0
    assert server.run("auto-update.sh") == (0, "") and server.version == server.first
    assert "không tự lấy lại" in server.run("auto-update.sh", "--status")[1]
    assert server.run("update.sh")[0] == 0  # by hand it still goes
    assert "không tự lấy lại" not in server.run("auto-update.sh", "--status")[1]
    newer = server.release("third")
    assert server.run("auto-update.sh")[0] == 0 and server.version == newer


@pytest.mark.parametrize("broken", [{"UP_FAILS": "1"}, {"SMOKE": "1"}])
@pytest.mark.parametrize("by", ["a person", "itself"])
def test_a_rejected_version_stays_rejected_when_the_way_back_takes_several_tries(
    server: Server, by: str, broken: dict[str, str]
) -> None:
    bad = server.release("second")
    if by == "a person":
        assert server.run("auto-update.sh")[0] == 0
        assert server.run("rollback.sh", **broken)[0] != 0
    else:  # it finds the version bad, and its own rollback fails as well
        assert server.run("auto-update.sh", **broken)[0] != 0
    skip = server.deploy / ".auto" / "skip"
    assert server.version == server.first and skip.read_text().strip() == bad
    assert server.run("rollback.sh", **broken)[0] != 0
    assert server.run("rollback.sh")[0] == 0
    assert skip.read_text().strip() == bad
    assert server.run("auto-update.sh") == (0, "") and server.version == server.first
    newer = server.release("third")
    assert server.run("auto-update.sh")[0] == 0 and server.version == newer


def test_an_update_that_a_person_already_took_back_is_not_judged_again(server: Server) -> None:
    """The script died in the swap, and the person's rollback failed before the next run came."""
    bad = server.release("second")
    unit = start_auto(server, UP_TAKES="2", UP_FAILS="1")
    wait_for(lambda: server.called(" up "))
    unit.kill()
    unit.wait(10)
    wait_for(lambda: "DỪNG" in (server.deploy / "last-run.log").read_text())
    assert server.run("rollback.sh", UP_FAILS="1")[0] != 0 and server.version == server.first
    code, out = server.run("auto-update.sh")
    assert code == 0 and server.first[:7] in out and not server.called("docker")
    assert "ĐANG DỪNG" in server.run("auto-update.sh", "--status")[1]
    assert server.run("rollback.sh")[0] == 0
    assert (server.deploy / ".auto" / "skip").read_text().strip() == bad
    assert server.run("auto-update.sh") == (0, "") and server.version == server.first


@pytest.fixture
def hung(server: Server, tmp_path: Path) -> Server:
    """HANGS names a command that never answers. The time limit is real but short."""
    real, docker = shutil.which("git"), STAND_INS["docker"]
    hang = '[ -z "${HANGS:-}" ] || case "$*" in *"$HANGS"*) exec /bin/sleep 60 ;; esac'
    tools = {
        "git": f'{hang}\nexec {real} "$@"',
        "docker": f'echo "docker $*" >>"$CALLS"\n{hang}\n{docker}',
        "timeout": """echo "timeout $*" >>"$CALLS"; shift 3
perl -e 'alarm 2; exec @ARGV' "$@"; code=$?; [ $code != 142 ] || code=124; exit $code""",
    }
    for name, body in tools.items():
        (tmp_path / "bin" / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / "bin" / name).chmod(0o755)
    return server


@pytest.mark.parametrize("command", ["ls-remote", "fetch"])
def test_a_github_that_never_answers_is_given_up_and_said(hung: Server, command: str) -> None:
    new = hung.release("second")
    started = time.monotonic()
    code, out = hung.run("auto-update.sh", HANGS=command)
    assert time.monotonic() - started < 30
    assert code == 0 and "GitHub" in out and hung.version == hung.first
    assert re.search(rf"^timeout -k 10 \d+ git {command} ", hung.calls.read_text(), re.MULTILINE)
    assert "GitHub" in hung.run("auto-update.sh", "--status")[1]
    assert hung.run("auto-update.sh")[0] == 0 and hung.version == new
    assert "GitHub" not in hung.run("auto-update.sh", "--status")[1]


def test_a_cleaning_that_hangs_does_not_undo_a_good_update(hung: Server) -> None:
    new = hung.release("second")
    started = time.monotonic()
    code, out = hung.run("update.sh", HANGS="image prune")
    assert time.monotonic() - started < 30
    assert code == 0 and "CHÚ Ý" in out and "XONG" in out and hung.version == new
    assert re.search(r"^timeout -k 10 \d+ docker image prune ", hung.calls.read_text(), re.MULTILINE)


@pytest.mark.parametrize("content", [SOUND + "# new\n", BROKEN])
@pytest.mark.parametrize("sent", [signal.SIGTERM, signal.SIGKILL])
def test_a_stop_during_the_swap_leaves_it_whole_and_the_next_run_judges_it(
    server: Server, content: str, sent: signal.Signals
) -> None:
    new = server.release(content, SMOKE)
    unit = start_auto(server, UP_TAKES="2")
    wait_for(lambda: server.called(" up "))
    unit.send_signal(sent)  # to the main process only: KillMode=process
    unit.wait(10)
    log = server.deploy / "last-run.log"
    wait_for(lambda: "XONG" in log.read_text() or "DỪNG" in log.read_text())
    code, out = server.run("auto-update.sh")
    assert code == 0 and new[:7] in out
    assert server.version == (server.first if content == BROKEN else new)
    assert (server.deploy / ".good").read_text().strip() == server.version
    assert server.run("auto-update.sh") == (0, "")


def test_a_stop_during_the_build_ends_the_build_and_puts_the_old_version_back(server: Server) -> None:
    server.release("second")
    unit = start_auto(server, BUILD_TAKES="4")
    wait_for(lambda: server.called(" build"))
    unit.terminate()
    unit.wait(10)
    wait_for(lambda: server.called("docker tag panxg-web:running panxg-web:latest"))
    assert server.version == server.first
    time.sleep(4)
    assert "new images" not in server.calls.read_text()
    code, out = server.run("auto-update.sh")
    assert code != 0 and "giữa chừng" in out and not server.called(" build")


def test_after_a_power_cut_during_the_build_the_old_version_is_put_back(server: Server) -> None:
    server.release("second")
    unit = start_auto(server, BUILD_TAKES="4")
    wait_for(lambda: server.called(" build"))
    os.killpg(unit.pid, signal.SIGKILL)
    unit.wait(10)
    assert server.version != server.first
    code, out = server.run("auto-update.sh")
    assert code != 0 and "giữa chừng" in out and server.version == server.first
    assert server.called("docker tag panxg-api:running panxg-api:latest") and not server.called(" up ")


def test_setup_installs_the_timer_of_the_updates_but_never_turns_it_on(server: Server) -> None:
    assert server.run("setup.sh", typed="thi.test.local\n\n")[0] == 0
    units = Path(server.env["SYSTEMD_DIR"])
    service = (units / "panxg-auto-update.service").read_text()
    assert f'ExecStart="{server.deploy.resolve()}/auto-update.sh"' in service
    assert "KillMode=process" in service and "SuccessExitStatus=75" in service
    assert "OnCalendar=" in (units / "panxg-auto-update.timer").read_text()
    assert not re.search(r"systemctl.*auto-update", server.calls.read_text())


def test_the_status_names_the_version_the_result_and_the_switch(server: Server) -> None:
    code, out = server.run("auto-update.sh", "--status")
    assert code == 0 and server.first[:7] in out and "đang BẬT" in out and "Chưa có lần nào" in out
    new = server.release("second")
    server.run("auto-update.sh")
    out = server.run("auto-update.sh", "--status", LOCKED="1")[1]
    assert f"Đã lên bản {new[:7]}" in out and "auto-update.sh" in out
    assert "Sao lưu hằng đêm: đang bật" in out
    assert "Sao lưu hằng đêm: LỖI" in server.run("auto-update.sh", "--status", BACKUP_BROKEN="1")[1]
    assert "Sao lưu hằng đêm: đang TẮT" in server.run("auto-update.sh", "--status", NO_TIMER="1")[1]
    assert server.run("auto-update.sh", "--now")[0] == 1 and server.version == new


def test_a_refused_script_says_that_the_server_is_updating_itself(server: Server) -> None:
    (server.deploy / ".lock").write_text("auto-update.sh 4242\n")
    code, out = server.run("setup.sh", typed="thi.test.local\n\n", LOCKED="1")
    assert code != 0 and "đang có lệnh khác" in out and "systemctl stop panxg-auto-update" in out
    assert "kill" not in out


# ---- create-admin.sh ----


def test_create_admin_puts_the_password_in_no_command_line(server: Server) -> None:
    code, out = server.run("create-admin.sh", typed="ceo@test.local\nzorb password 1\nzorb password 1\n")
    assert code == 0, out
    assert server.called("npa-create-admin")
    assert "zorb" not in out + server.calls.read_text()
    code, out = server.run("create-admin.sh", typed="ceo@test.local\nzorb password 1\nzorb password 2\n")
    assert code != 0 and "không giống nhau" in out and not server.called("npa-create-admin")


# ---- backup.sh, with a stand-in for the containers ----

DOCKER = """
case "$*" in
  *" run "*) touch "$STARTED"; [ -z "${HUNG:-}" ] || exec /bin/sleep 60 ;;
  *pg_dumpall*) echo "CREATE ROLE npa_app;" ;;
  *pg_restore*) cat >/dev/null ;;
  *" -c "*) echo 1048580 ;;
  *psql*) cat >/dev/null; printf '{"tests" : 0, "test_assets" : 0}\\n\\ndump' ;;
esac"""


@pytest.fixture
def backups(server: Server, tmp_path: Path) -> Path:
    """A server on which the real backup.sh runs."""
    shutil.copy(DEPLOY / "backup.sh", server.deploy)
    tools = {
        "docker": DOCKER,
        "df": "echo; echo a b c 9999999",
    }
    if not shutil.which("timeout"):  # macOS; called as: timeout --foreground -k 10 <seconds> <command>
        tools["timeout"] = """shift 3; perl -e 'alarm shift; exec @ARGV' "$@"; [ $? = 0 ] || exit 124"""
    stand_ins(tmp_path / "bin", tools)
    server.env |= {"BACKUP_DIR": str(tmp_path / "backups"), "STARTED": str(tmp_path / "started")}
    return tmp_path / "backups"


def test_a_backup_never_deletes_itself_after_a_clock_that_was_wrong(server: Server, backups: Path) -> None:
    ahead = [f"209901{day:02}T193000Z" for day in range(1, 15)]
    for name in ("20260101T193000Z", *ahead):
        (backups / name).mkdir(parents=True)
    code, out = server.run("backup.sh")
    [made] = {p.name for p in backups.glob("2*Z")} - {"20260101T193000Z", *ahead}
    assert code == 0 and f"XONG: {backups / made}" in out and (backups / made / "db.dump").exists()
    assert "CHÚ Ý" in out and "ở tương lai" in out and ahead[-1] in out
    assert len(list(backups.glob("2*Z"))) == 16

    for name in ahead:
        (backups / name).rmdir()
    code, out = server.run("backup.sh")
    assert code == 0 and "CHÚ Ý" not in out


def test_a_backup_in_a_folder_with_other_files_deletes_none_of_them(server: Server, backups: Path) -> None:
    mine = [backups / "files" / name for name in ("Makefile", "tests/README", "tests/a/LICENSE")]
    mine += [backups / "notes.partial", backups / "AZ.partial" / "x"]
    ours = backups / "files/tests/a/0b80ba78-1db7-48eb-bb87-5590acccf199"
    stale = backups / "20260101T193000Z.partial" / "db.dump"
    for path in (*mine, ours, stale):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("mine")
    backups.chmod(0o755)
    link = backups.with_name("link")
    link.symlink_to(backups)
    code, out = server.run("backup.sh", BACKUP_DIR=str(link))
    assert code == 0, out
    assert all(path.read_text() == "mine" for path in mine)
    assert not ours.exists() and not stale.parent.exists()
    # Its mode stays too, and what the backup adds is still for the owner only.
    assert stat.S_IMODE(backups.stat().st_mode) == 0o755
    [made] = backups.glob("2*Z")
    assert {stat.S_IMODE(p.stat().st_mode) for p in (made, *made.iterdir())} == {0o700, 0o600}


def test_a_backup_folder_cannot_be_named_through_dots(server: Server, backups: Path) -> None:
    folder = f"{backups}/none/../../panxg/DEV/x"
    code, out = server.run("backup.sh", BACKUP_DIR=folder)
    assert code != 0 and ".." in out and not (server.repo / "DEV" / "x").exists() and not backups.exists()


def test_a_backup_that_hangs_ends_in_time_and_leaves_nothing_running(server: Server, backups: Path) -> None:
    started = time.monotonic()
    code, out = server.run("backup.sh", HUNG="1", BACKUP_LIMIT="4")
    assert time.monotonic() - started < 30
    assert code != 0 and "SAO LƯU LỖI" in out and "quá" in out and "XONG" not in out
    assert Path(server.env["STARTED"]).exists() and not list(backups.glob("2*"))
    calls = server.calls.read_text()
    assert calls.rindex("docker rm -f panxg-files") > calls.rindex(" run ")


def test_a_refused_script_says_that_a_backup_has_the_lock_and_where_its_log_is(server: Server) -> None:
    (server.deploy / ".lock").write_text("backup.sh 4242\n")
    code, out = server.run("update.sh", LOCKED="1")
    assert code != 0 and "đang có lệnh khác" in out and "deploy/backup.sh" in out
    assert "journalctl -u panxg-backup" in out and "systemctl stop panxg-backup" in out
    assert "last-run.log" not in out


def test_the_six_tries_of_a_night_fit_in_their_window(server: Server) -> None:
    assert server.run("setup.sh", typed="thi.test.local\n\n")[0] == 0
    unit = (Path(server.env["SYSTEMD_DIR"]) / "panxg-backup.service").read_text()
    seconds = {"min": 60, "h": 3600}

    def value(name: str) -> int:
        found = re.search(rf"^{name}=(\d+)(min|h)?$", unit, re.MULTILINE)
        assert found
        return int(found[1]) * seconds.get(found[2], 1)

    script = (DEPLOY / "backup.sh").read_text()
    wait, limit = (re.search(p, script) for p in (r"lock (\d+)", r"BACKUP_LIMIT:-(\d+)"))
    assert wait and limit
    assert int(wait[1]) + int(limit[1]) < value("TimeoutStartSec")
    tries = value("StartLimitBurst")
    assert tries * (value("TimeoutStartSec") + value("RestartSec")) < value("StartLimitIntervalSec") < 86400
    assert tries * (int(limit[1]) + value("RestartSec")) <= 3 * 3600  # a hung file store: free by the morning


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
        (6, {"CUT_AT": "60"}, "bị ngắt"),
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


def test_pull_keeps_the_good_copy_when_the_one_on_the_server_is_damaged(
    server: Server, remote: Path, tmp_path: Path
) -> None:
    old, new = make_backup(remote, 30), make_backup(remote, 6)
    assert server.run("pull-backup.sh", "root@203.0.113.7")[0] == 0
    mac = tmp_path / "PANXG-backup"
    good = {p: p.read_bytes() for p in mac.rglob("*") if p.is_file()}

    pdf = remote / "files" / "zorb.pdf"
    for damaged in ([old / "db.dump"], [old / "db.dump", new / "db.dump", pdf]):
        for content in (b"", b"overwritten"):
            for path in damaged:
                path.write_bytes(content)
            for _ in range(2):  # it does not go quiet
                code, out = server.run("pull-backup.sh", "root@203.0.113.7")
                assert code != 0 and "XONG" not in out, out
                assert all(str(path.relative_to(remote)) in out for path in damaged)
                assert {p: p.read_bytes() for p in mac.rglob("*") if p.is_file()} == good

    # The same size and time, so only the content tells.
    for path in (old / "db.dump", new / "db.dump", pdf):
        path.write_bytes(good[mac / path.relative_to(remote)])
    at = (old / "db.dump").stat()
    (old / "db.dump").write_text("dumq")
    os.utime(old / "db.dump", ns=(at.st_atime_ns, at.st_mtime_ns))
    code, out = server.run("pull-backup.sh", "root@203.0.113.7")
    assert code != 0 and f"{old.name}/db.dump" in out


def test_a_pull_that_was_cut_off_is_finished_by_the_next_one(
    server: Server, remote: Path, tmp_path: Path
) -> None:
    new = make_backup(remote, 6)
    (new / "db.dump").write_bytes(os.urandom(3_000_000))
    names = ("db.dump", "roles.sql", "manifest.json", "../files/zorb.pdf")
    sums = [f"{hashlib.sha256((new / name).read_bytes()).hexdigest()}  {name}\n" for name in names]
    (new / "SHA256SUMS").write_text("".join(sums))
    dump = tmp_path / "PANXG-backup" / new.name / "db.dump"
    code, out = server.run("pull-backup.sh", "root@203.0.113.7", CUT_AT="1000000")
    assert code != 0 and "bị ngắt" in out and not dump.exists()
    # Whatever left it there, half a file does not count as arrived.
    dump.parent.mkdir(parents=True, exist_ok=True)
    dump.write_bytes((new / "db.dump").read_bytes()[:1_000_000])
    code, out = server.run("pull-backup.sh", "root@203.0.113.7")
    assert code != 0 and "db.dump" in out
    dump.unlink()  # what the message says to do
    assert server.run("pull-backup.sh", "root@203.0.113.7")[0] == 0
    assert dump.read_bytes() == (new / "db.dump").read_bytes()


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
        assert not to.exists() and not server.called("ssh")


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


# ---- add-tunnel-user.sh ----

ROLE_PASSWORD = "e" * 48
PUBLIC_KEY = "ssh-ed25519 " + "AAAAC3NzaC1lZDI1NTE5AAAAI" + "B" * 43
HOME_OF_TUNNEL = "tunnel-home"
USERS = {  # the user database of the server is the file $PASSWD
    "getent": 'grep "^$2:" "$PASSWD"',
    "useradd": """
while [ $# -gt 1 ]; do case "$1" in --home-dir) home=$2 ;; --comment) note=$2 ;; esac; shift; done
echo "$1:x:999:999:$note:$home:/bin/sh" >>"$PASSWD" """,
    "id": 'case "$1" in -u) if [ $# = 1 ]; then echo 0; else echo 999; fi ;; esac',
    "chgrp": "",
    "userdel": '[ -z "${BUSY_USER:-}" ] && : >"$PASSWD"',
    "loginctl": "",
    "sshd": 'printf "allowtcpforwarding yes\nforcecommand none\n%s\n" "${SSHD_RULE:-permitopen any}"',
}


@pytest.fixture
def tunnel_home(server: Server, tmp_path: Path) -> Path:
    stand_ins(tmp_path / "bin", USERS)
    (tmp_path / "passwd").write_text("")
    server.env |= {"PASSWD": str(tmp_path / "passwd"), "TUNNEL_HOME": str(tmp_path / HOME_OF_TUNNEL)}
    return tmp_path / HOME_OF_TUNNEL


def add_key(
    server: Server, key: str = PUBLIC_KEY, password: str = ROLE_PASSWORD, **settings: str
) -> tuple[int, str]:
    return server.run("add-tunnel-user.sh", key, typed=f"{password}\n", **settings)


def test_the_key_of_the_worker_opens_two_ports_and_nothing_else(server: Server, tunnel_home: Path) -> None:
    code, out = add_key(server, f"{PUBLIC_KEY} someone@mac")
    assert code == 0 and "XONG" in out and "CHÚ Ý" not in out, out
    keys = tunnel_home / ".ssh" / "authorized_keys"
    # One command and no forwarding: with it, -R could fill /tmp of the server with sockets.
    assert keys.read_text() == f'restrict,command="{tunnel_home}/tunnel" {PUBLIC_KEY} panxg-worker\n'
    # That command is an sshd of ours, for this user only.
    rules = dict(line.split(" ", 1) for line in (tunnel_home / "sshd_config").read_text().splitlines())
    assert rules["PermitOpen"] == "127.0.0.1:15432 127.0.0.1:19000" and rules["AllowTcpForwarding"] == "local"
    for name in ("AllowStreamLocalForwarding", "AllowAgentForwarding", "PermitTunnel", "PermitTTY"):
        assert rules[name] == "no"
    assert "Subsystem" not in rules and int(rules["ClientAliveInterval"]) > 0
    assert (tunnel_home / "keys").read_text() == f"{PUBLIC_KEY}\n"
    # Two connections, each with a limit, are far from the 100 of the database.
    tunnel = (tunnel_home / "tunnel").read_text()
    assert "ulimit -n 40\n" in tunnel and "for slot in 1 2; do" in tunnel
    [limit] = Path(server.env["SYSTEMD_DIR"]).glob("user-*.slice.d/panxg.conf")
    assert limit.parent.name == "user-999.slice.d" and "TasksMax=60\n" in limit.read_text()
    assert stat.S_IMODE((tunnel_home / "host_key").stat().st_mode) == 0o640
    # sshd reads these as that user, who must not be able to change them.
    for path in (keys, keys.parent, tunnel_home, *tunnel_home.iterdir()):
        assert not stat.S_IMODE(path.stat().st_mode) & 0o022, path

    # The one thing it tells: the version, also in the middle of an update, and the shape of its database.
    ask = [rules["ForceCommand"]]

    def answer() -> list[str]:
        return subprocess.run(ask, capture_output=True, text=True, env=server.env).stdout.split()

    shape = server.git("rev-parse", f"HEAD:{MIGRATIONS}")
    assert answer() == [server.first, shape]
    (server.deploy / ".good").unlink()
    second = server.release("second", f"{MIGRATIONS}/0002_zorb.sql")
    server.git("fetch", "-q", "origin")
    server.git("checkout", "-q", "--detach", second)
    assert answer() == [second, server.git("rev-parse", f"HEAD:{MIGRATIONS}")] and answer()[1] != shape


# Only for a Mac, which has no flock. The lock is as real: flock -n -E <code> <file> <command>
FLOCK = """#!/usr/bin/env python3
import fcntl, subprocess, sys
_, _, _, code, path, *command = sys.argv
try:
    fcntl.flock(lock := open(path), fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(int(code))
sys.exit(subprocess.run(command).returncode)
"""


def test_a_third_connection_with_the_key_is_refused_while_two_are_open(
    server: Server, tunnel_home: Path, tmp_path: Path
) -> None:
    """Each one can hold about 33 of the 100 connections that the database takes."""
    assert add_key(server)[0] == 0
    (tmp_path / "mac").mkdir()
    for name, body in {"flock": FLOCK, "sshd": "#!/bin/sh\necho open; ulimit -n; exec cat\n"}.items():
        (tmp_path / "mac" / name).write_text(body)
        (tmp_path / "mac" / name).chmod(0o755)
    # The script as it is, but with an sshd that stays until its input ends. A real flock comes first.
    script = (tunnel_home / "tunnel").read_text()
    assert script.count("/usr/sbin/sshd") == 1
    script = script.replace("/usr/sbin/sshd", str(tmp_path / "mac/sshd"))
    env = {"PATH": f"{os.environ['PATH']}:{tmp_path / 'mac'}"}

    def connect() -> subprocess.Popen[str]:
        pipe = subprocess.PIPE
        return subprocess.Popen(
            ["sh", "-c", script], env=env, stdin=pipe, stdout=pipe, stderr=pipe, text=True
        )

    def is_open(connection: subprocess.Popen[str]) -> bool:
        assert connection.stdout
        return connection.stdout.readline() == "open\n" and connection.stdout.readline() == "40\n"

    first, second = connect(), connect()
    try:
        assert is_open(first) and is_open(second)
        out, err = connect().communicate(timeout=20)
        assert out == "" and "đủ hai kết nối" in err
        first.communicate(timeout=20)  # it ends, and its place is free again
        first = connect()
        assert is_open(first)
    finally:
        first.communicate(timeout=20)
        second.communicate(timeout=20)


def test_the_worker_gets_a_role_of_its_own_and_its_password_is_in_no_command_line(
    server: Server, tunnel_home: Path, tmp_path: Path
) -> None:
    stand_ins(tmp_path / "bin", {"docker": 'cat >>"$HOME/sql"'})
    assert add_key(server)[0] == 0
    sent = (tmp_path / "sql").read_text()
    assert f"alter role npa_worker password '{ROLE_PASSWORD}'" in sent and "create role npa_worker" in sent
    assert ROLE_PASSWORD not in server.calls.read_text()
    assert server.run("add-tunnel-user.sh", "--remove")[0] == 0
    assert "drop role npa_worker" in (tmp_path / "sql").read_text()


@pytest.mark.parametrize("password", ["", "zorb", "'; drop table users; --"])
def test_the_tunnel_script_takes_only_a_password_of_the_worker(
    server: Server, tunnel_home: Path, password: str
) -> None:
    code, out = add_key(server, password=password)
    assert code != 0 and "worker.sh --setup" in out
    assert not server.called("useradd") and not server.called("docker")


def test_a_new_key_replaces_the_old_one_and_remove_leaves_nothing(server: Server, tunnel_home: Path) -> None:
    other = PUBLIC_KEY.replace("B", "C")
    for key in (PUBLIC_KEY, other):
        assert add_key(server, key)[0] == 0
    assert other in (tunnel_home / ".ssh" / "authorized_keys").read_text()
    assert PUBLIC_KEY not in (tunnel_home / ".ssh" / "authorized_keys").read_text()
    assert not server.called("useradd")  # the user was there
    (tunnel_home / ".ssh" / "authorized_keys.new").touch()  # left by a stop between two steps
    for _ in range(2):
        code, out = server.run("add-tunnel-user.sh", "--remove")
        assert code == 0 and "XONG" in out, out
        assert not tunnel_home.exists() and not Path(server.env["PASSWD"]).read_text()
        assert not list(Path(server.env["SYSTEMD_DIR"]).glob("user-*"))


def test_the_key_goes_even_when_the_database_does_not_answer(
    server: Server, tunnel_home: Path, tmp_path: Path
) -> None:
    assert add_key(server)[0] == 0
    stand_ins(tmp_path / "bin", {"docker": "exit 1"})
    code, out = server.run("add-tunnel-user.sh", "--remove")
    assert code != 0 and "Khóa của máy Mac đã bị gỡ" in out and not tunnel_home.exists()


def test_the_tunnel_script_leaves_the_user_of_someone_else_alone(server: Server, tunnel_home: Path) -> None:
    Path(server.env["PASSWD"]).write_text("panxg-tunnel:x:1001:1001:An:/home/an:/bin/bash\n")
    for argument in (PUBLIC_KEY, "--remove"):
        code, out = server.run("add-tunnel-user.sh", argument)
        assert code != 0 and "người khác tạo" in out
        assert not server.called("useradd") and not server.called("userdel") and not server.called("loginctl")


@pytest.mark.parametrize(
    "key",
    ["", "zorb", "ssh-rsa AAAA", f'command="sh" {PUBLIC_KEY}', PUBLIC_KEY[:-3], f"{PUBLIC_KEY}$(zorb)"],
)
def test_the_tunnel_script_takes_only_a_public_key(server: Server, tunnel_home: Path, key: str) -> None:
    code, out = add_key(server, key)
    assert code != 0 and "cách dùng" in out and not server.called("useradd") and not tunnel_home.exists()


def test_the_tunnel_script_shows_a_rule_of_ssh_and_keeps_it(server: Server, tunnel_home: Path) -> None:
    code, out = add_key(server, SSHD_RULE="allowusers root")
    assert code == 0 and "CHÚ Ý" in out and "allowusers root" in out


# ---- new-passwords.sh ----


@pytest.fixture
def leaked(server: Server, tunnel_home: Path, tmp_path: Path) -> Server:
    """A site with a worker, and a Docker that writes down what is sent to the database."""
    first = """
case "$*" in
  *psql*"-d npa") cat >>"$HOME/sql"; [ -z "${SQL_FAILS:-}" ]; exit ;;
  *"exec -T api python"*) cat >"$HOME/old"; [ -z "${OLD_WORKS:-}" ]; exit ;;
esac"""
    docker = first + STAND_INS["docker"]
    stand_ins(tmp_path / "bin", {"docker": docker})
    lines = {"SITE_ADDRESS": "thi.test.local", **VALUES, "GOOGLE_CLIENT_ID": GOOGLE_ID}
    (server.deploy / ".env").write_text("".join(f"{k}={v}\n" for k, v in lines.items()))
    assert add_key(server)[0] == 0
    (tmp_path / "sql").unlink()
    return server


def test_new_passwords_replace_all_four_and_sign_everyone_out(
    leaked: Server, tunnel_home: Path, tmp_path: Path
) -> None:
    before = leaked.settings
    code, out = leaked.run("new-passwords.sh", typed="doi\n")
    assert code == 0 and "XONG" in out, out
    now = leaked.settings
    assert not {now[name] for name in SECRETS} & set(before.values()) and len({now[n] for n in SECRETS}) == 4
    assert all(re.fullmatch("[0-9a-f]{48}", now[name]) for name in SECRETS)
    assert now["GOOGLE_CLIENT_ID"] == GOOGLE_ID and now["SITE_ADDRESS"] == before["SITE_ADDRESS"]
    assert stat.S_IMODE((leaked.deploy / ".env").stat().st_mode) == 0o600
    sent, calls = (tmp_path / "sql").read_text(), leaked.calls.read_text()
    assert f"alter role npa_owner password '{now['POSTGRES_PASSWORD']}'" in sent
    assert f"alter role npa_app password '{now['APP_DB_PASSWORD']}'" in sent
    assert (tmp_path / "old").read_text().split() == [before[name] for name in SECRETS]
    # The key first, a backup before any change, and no session can be made after the old ones have ended.
    steps = ["loginctl", "backup.sh", "stop web api", "update sessions set revoked_at", "--wait-timeout"]
    places = [calls.index(step) for step in steps]
    assert places == sorted(places) and "update password_resets set used_at" in calls
    assert not tunnel_home.exists() and "READER_DB_PASSWORD" not in now
    assert (leaked.deploy / ".good").read_text().strip() == leaked.version
    for secret in (*(before[n] for n in SECRETS), *(now[n] for n in SECRETS)):
        assert secret not in calls + out


@pytest.mark.parametrize(
    ("typed", "world", "said"),
    [
        ("", {}, "chưa làm gì"),
        ("doi\n", {"BACKUP_FAILS": "1"}, "chưa đổi mật khẩu nào"),
        ("doi\n", {"LOCKED": "1"}, "đang có lệnh khác"),
    ],
)
def test_new_passwords_that_stop_early_change_none(
    leaked: Server, tunnel_home: Path, typed: str, world: dict[str, str], said: str
) -> None:
    before = (leaked.deploy / ".env").read_text()
    code, out = leaked.run("new-passwords.sh", typed=typed, **world)
    assert code != 0 and said in out and (leaked.deploy / ".env").read_text() == before
    assert (leaked.deploy / ".good").exists() and not leaked.called("stop web api")
    assert "LOCKED" not in world or (tunnel_home.exists() and not leaked.called("docker"))


@pytest.mark.parametrize("world", [{"SQL_FAILS": "1"}, {"UP_FAILS": "1"}, {"OLD_WORKS": "1"}, {"SMOKE": "1"}])
def test_new_passwords_that_stop_halfway_are_finished_by_the_same_command(
    leaked: Server, tunnel_home: Path, world: dict[str, str]
) -> None:
    server = leaked
    if "SQL_FAILS" in world:  # only the change: without the role of the worker nothing else asks this way
        assert server.run("add-tunnel-user.sh", "--remove")[0] == 0
        (server.deploy / "add-tunnel-user.sh").write_text("#!/bin/sh\n")
    code, out = server.run("new-passwords.sh", typed="doi\n", **world)
    assert code != 0 and "Chạy lại: deploy/new-passwords.sh" in out and "XONG: đã đổi" not in out, out
    assert not (server.deploy / ".good").exists()  # auto-update.sh keeps away from it
    code, out = server.run("new-passwords.sh", typed="doi\n")
    assert code == 0 and (server.deploy / ".good").exists(), out


def test_new_passwords_replace_that_of_the_worker_on_the_server_too(leaked: Server, tmp_path: Path) -> None:
    with (leaked.deploy / ".env").open("a") as env:
        env.write(f"GEMINI_API_KEY={GEMINI}\nREADER_DB_PASSWORD={'e' * 48}\n")
    code, out = leaked.run("new-passwords.sh", typed="doi\n", READER_DB_PASSWORD="f" * 48)
    assert code == 0, out
    now = leaked.settings
    assert re.fullmatch("[0-9a-f]{48}", now["READER_DB_PASSWORD"]) and now["GEMINI_API_KEY"] == GEMINI
    assert now["READER_DB_PASSWORD"] not in ("e" * 48, *(now[name] for name in SECRETS))
    assert "'npa_reader'" in (tmp_path / "sql").read_text() and leaked.called("stop web api worker")
    assert now["READER_DB_PASSWORD"] not in out + leaked.calls.read_text()


def test_new_passwords_clear_what_a_killed_replacement_left_before_starting_anything(
    leaked: Server, tmp_path: Path
) -> None:
    docker = tmp_path / "bin" / "docker"
    left = """
case "$*" in
  "ps -aq"*_panxg-*) [ ! -f "$HOME/left" ] || echo 0123456789ab; exit ;;
  "rm -f 0123456789ab") rm "$HOME/left"; exit ;;
  *" up "*) [ ! -f "$HOME/left" ] || { echo "name is in use" >&2; exit 1; } ;;
esac"""
    stand_ins(tmp_path / "bin", {"docker": left + docker.read_text().partition('"$CALLS"')[2]})
    (tmp_path / "left").touch()
    code, out = leaked.run("new-passwords.sh", typed="doi\n")
    assert code == 0 and "CHÚ Ý" not in out and "name is in use" not in out, out


def test_new_passwords_do_not_wait_for_ever_for_the_database(
    leaked: Server, tunnel_home: Path, tmp_path: Path
) -> None:
    # timeout -k 10 <seconds> <command>
    timeout = 'shift 3; case "$*" in *" up "*) exit 124 ;; esac; exec "$@"'
    stand_ins(tmp_path / "bin", {"timeout": timeout})
    out = leaked.run("new-passwords.sh", typed="doi\n")[1]
    assert "không trả lời sau 5 phút" in out and "chạy lại: deploy/new-passwords.sh" in out
    assert not tunnel_home.exists()  # the key goes in any case


def test_new_passwords_on_a_full_disk_say_what_to_do(leaked: Server) -> None:
    before = (leaked.deploy / ".env").read_text()
    (leaked.deploy / ".env.new").mkdir()  # nothing can be written there
    code, out = leaked.run("new-passwords.sh", typed="doi\n")
    assert code != 0 and "DỪNG: không ghi được deploy/.env" in out and "deploy/new-passwords.sh" in out
    assert (leaked.deploy / ".env").read_text() == before


def test_new_passwords_win_over_old_ones_in_the_terminal(leaked: Server, tmp_path: Path) -> None:
    stand_ins(tmp_path / "bin", {"docker": 'env >>"$HOME/env"' + STAND_INS["docker"]})
    leaked.run("new-passwords.sh", typed="doi\n", **{name: "f" * 48 for name in SECRETS})
    assert leaked.called(" up -d --wait --wait-timeout") and "f" * 48 not in (tmp_path / "env").read_text()


# ---- worker.sh, on the Mac ----

SITE = "https://thi.test.local"
VALUES = {name: digit * 48 for name, digit in zip(SECRETS, "abcd", strict=True)}
GEMINI = "zorb-gemini-key"
# The server is a folder. `-N` is the tunnel, which holds until the file `cut` appears. The file `version` is
# what the server runs, and the file `no` is why it does not take the key.
SSH_WORKER = """
import os, pathlib, re, socket, subprocess, sys, time
args, home = sys.argv[1:], pathlib.Path(os.environ["HOME"])
if "panxg-tunnel@" not in " ".join(args):  # the administrator
    # Without -n it reads all there is, as the real one does: what is typed next would be gone.
    typed = "" if args[0] == "-n" else sys.stdin.read()
    command = args[-1].replace("sudo -n ", "").replace("/opt/panxg/DEV/deploy", os.environ["THERE"])
    sys.exit(subprocess.run(["sh", "-c", command], input=typed, text=True).returncode)
if "-L" in args:  # whichever command opens a port
    (home / "opened").open("a").write(" ".join(args) + "\\n")
if "-O" in args:
    sys.exit((home / "busy").exists())
if (home / "no").exists():
    sys.exit((home / "no").read_text())
if "-N" not in args:
    # What the server says about itself. It has its own clone, so no GitHub is needed for it.
    commit = (home / "version").read_text()
    if not (home / "silent").exists():
        shape = commit + ":" + os.environ["SHAPE"]
        ask = ["git", "-C", os.environ["ORIGIN"], "rev-parse", "-q", "--verify", shape]
        print(commit, subprocess.run(ask, capture_output=True, text=True).stdout.strip())
    sys.exit()
[path] = [a.partition("=")[2] for a in args if a.startswith("ControlPath=")]
listener = socket.socket(socket.AF_UNIX)
listener.bind(path)
(home / "ssh.pid").write_text(str(os.getpid()))
while not (home / "cut").exists():
    time.sleep(0.05)
os.unlink(path)
sys.exit(255)
"""
# Writes down what it got. `reading` in its folder: a file is being read, so a stop has to wait for it.
WORKER = """#!/bin/sh
env >"$HOME/worker-env.new"; ps -o args= -p $$ >"$HOME/worker-args"; echo $$ >"$HOME/worker.pid"
trap 'while [ -f "$HOME/reading" ]; do sleep 0.1; done; echo "worker ended by itself"; exit 0' TERM INT
mv "$HOME/worker-env.new" "$HOME/worker-env"
while [ ! -f "$HOME/crash" ]; do sleep 0.1; done
exit 3
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class Mac:
    """The Mac and the server are the same clone here: only `version` says what the server runs."""

    def __init__(self, server: Server, home: Path) -> None:
        self.server, self.home, self.process = server, home, None
        dev = server.repo / "DEV"
        for path, body in {
            "backend/.venv/bin/npa-worker": WORKER,
            "backend/.venv/bin/python": '#!/bin/sh\n[ ! -f "$HOME/bad" ] || ! cat "$HOME/bad" >&2\n',
            "ocr/.venv/bin/python": "",
            "ocr/home/models/x": "",
        }.items():
            (dev / path).parent.mkdir(parents=True, exist_ok=True)
            (dev / path).write_text(body)
            (dev / path).chmod(0o755)
        tools = {
            "ssh": 'exec python3 "$HOME/bin/tunnel.py" "$@"',
            "uv": "",
            "caffeinate": "",
            "ssh-keygen": 'for f; do :; done; echo private >"$f"; echo "$PUBLIC_KEY me@mac" >"$f.pub"',
        }
        stand_ins(home / "bin", tools)
        (home / "bin" / "tunnel.py").write_text(SSH_WORKER)
        (home / "there").mkdir()
        lines = {"SITE_ADDRESS": "thi.test.local", "PUBLIC_URL": SITE, **VALUES}
        (home / "there/.env").write_text("".join(f"{k}={v}\n" for k, v in lines.items()))
        added = '#!/bin/sh\necho "$1" >"$HOME/added"; cat >"$HOME/role-password"\n'
        (home / "there/add-tunnel-user.sh").write_text(added)
        (home / "there/add-tunnel-user.sh").chmod(0o755)
        server.env |= {"THERE": str(home / "there"), "PUBLIC_KEY": PUBLIC_KEY, "VERSION_EVERY": "1"}
        server.env |= {"ORIGIN": str(server.origin), "SHAPE": MIGRATIONS}
        (home / "version").write_text(server.first)

    def setup(self, typed: str = f"{GEMINI}\n") -> tuple[int, str]:
        return self.server.run("worker.sh", "--setup", f"root@{IP}", typed=typed)

    def ended_soon(self) -> None:
        pids = [int((self.home / name).read_text()) for name in ("ssh.pid", "worker.pid")]
        wait_for(lambda: not any(map(alive, pids)))

    @property
    def settings(self) -> Path:
        return self.server.deploy / "worker.env"

    @property
    def said(self) -> str:
        return (self.home / "said").read_text()

    def start(self, **settings: str) -> None:
        self.server.calls.write_text("")
        with (self.home / "said").open("w") as said:
            self.process = subprocess.Popen(
                [str(self.server.deploy / "worker.sh")], env=self.server.env | settings,
                stdin=subprocess.DEVNULL, stdout=said, stderr=said, start_new_session=True,
            )  # fmt: skip
        wait_for(lambda: "Đang chờ file đề" in self.said and (self.home / "worker-env").exists())

    def press_ctrl_c(self) -> None:
        assert self.process
        os.killpg(self.process.pid, signal.SIGINT)  # as a terminal does: the whole group in the foreground

    def ended(self) -> int:
        """The exit code, once nothing that worker.sh started is left."""
        assert self.process
        code = self.process.wait(30)
        for name in ("ssh.pid", "worker.pid"):
            assert not alive(int((self.home / name).read_text())), name
        return code


@pytest.fixture
def mac(server: Server, tmp_path: Path) -> Iterator[Mac]:
    mac = Mac(server, tmp_path)
    yield mac
    if mac.process and mac.process.poll() is None:  # a test that failed; the second one stops at once
        mac.process.terminate()
        time.sleep(2)
        mac.process.terminate()
        mac.process.wait(30)


def test_worker_setup_takes_the_passwords_and_shows_none(mac: Mac) -> None:
    code, out = mac.setup()
    assert code == 0 and "XONG" in out, out
    text = mac.settings.read_text()
    assert stat.S_IMODE(mac.settings.stat().st_mode) == 0o600
    values = dict(line.split("=", 1) for line in text.splitlines() if not line.startswith("#"))
    assert {values[n] for n in SECRETS[2:]} == {VALUES[n] for n in SECRETS[2:]}
    role_password = (mac.home / "role-password").read_text().strip()
    assert values["WORKER_DB_PASSWORD"] == role_password and re.fullmatch("[0-9a-f]{48}", role_password)
    assert values["PUBLIC_URL"] == SITE and values["HOST"] == IP and values["GEMINI_API_KEY"] == GEMINI
    # The owner of the database and the role of the API, which can sign anyone in, stay on the server.
    for name in SECRETS[:2]:
        assert VALUES[name] not in text and name not in values
    assert (mac.home / "added").read_text() == f"{PUBLIC_KEY} me@mac\n"
    for secret in (*VALUES.values(), GEMINI, role_password):
        assert secret not in out + mac.server.calls.read_text()
    assert mac.server.git("status", "--porcelain") == ""  # Git ignores all of it

    # Again, after a new domain: what was typed in on the Mac stays.
    mac.settings.write_text(text.replace("AI_EXPLANATIONS=", "AI_EXPLANATIONS=1"))
    code, out = mac.setup(typed="\n")
    text = text.replace(role_password, (mac.home / "role-password").read_text().strip())
    assert code == 0 and mac.settings.read_text() == text.replace("AI_EXPLANATIONS=", "AI_EXPLANATIONS=1")
    names = {line.split("=")[0] for line in (DEPLOY / "worker.env.example").read_text().splitlines()}
    assert {n for n in names if not n.startswith("#")} == set(values)


def test_worker_setup_without_a_gemini_key_says_so(mac: Mac) -> None:
    code, out = mac.setup(typed="\n")
    assert code != 0 and "GEMINI_API_KEY" in out and "XONG" not in out


@pytest.mark.parametrize("name", ["", "-oProxyCommand=zorb", "root@a b", "root@$(zorb)", "root@-x"])
def test_worker_setup_takes_only_a_name_of_a_server(mac: Mac, name: str) -> None:
    assert mac.server.run("worker.sh", "--setup", name)[0] == 2
    assert not mac.server.called("ssh")


def test_the_worker_gets_the_settings_of_the_server_whatever_the_terminal_holds(mac: Mac) -> None:
    assert mac.setup()[0] == 0
    dev = {
        "DATABASE_URL": "postgres://npa_app:dev@127.0.0.1:5433/npa", "DATABASE_OWNER_URL": "dev-owner",
        "S3_ENDPOINT": "http://dev", "S3_BUCKET": "dev", "S3_SECRET_KEY": "dev", "GEMINI_API_KEY": "dev",
        "GEMINI_MODEL": "dev", "AI_EXPLANATIONS": "1", "GROQ_API_KEY": "dev", "PGHOST": "dev",
        "PGOPTIONS": "dev", "AWS_ENDPOINT_URL": "http://dev", "HTTPS_PROXY": "http://dev", "APP_ENV": "dev",
    }  # fmt: skip
    mac.start(**dev)
    lines = mac.said.splitlines()
    assert SITE in lines[0] and "TRANG THẬT" in lines[0] and "tắt" in lines[1]
    got = dict(line.split("=", 1) for line in (mac.home / "worker-env").read_text().splitlines())
    url = got["DATABASE_URL"]
    password = (mac.home / "role-password").read_text().strip()
    assert url.startswith(f"postgres://npa_worker:{password}@127.0.0.1:25432/npa?options=")
    assert got["S3_ENDPOINT"] == "http://127.0.0.1:29000" and got["S3_PUBLIC_ENDPOINT"] == SITE
    assert (got["S3_BUCKET"], got["S3_ACCESS_KEY"]) == ("npa-files", VALUES["S3_ACCESS_KEY"])
    assert (got["S3_SECRET_KEY"], got["GEMINI_API_KEY"]) == (VALUES["S3_SECRET_KEY"], GEMINI)
    assert not got["AI_EXPLANATIONS"] and "dev" not in {v for k, v in got.items() if k != "HOME"}
    assert not {"DATABASE_OWNER_URL", "PGHOST", "PGOPTIONS", "AWS_ENDPOINT_URL", "HTTPS_PROXY"} & set(got)
    calls = mac.server.calls.read_text()
    for secret in (*VALUES.values(), GEMINI, password):
        assert secret not in mac.said + calls + (mac.home / "worker-args").read_text()
    worker_pid = (mac.home / "worker.pid").read_text().strip()
    assert f"caffeinate -i -w {worker_pid}\n" in calls


def test_ctrl_c_ends_the_worker_and_the_tunnel(mac: Mac) -> None:
    assert mac.setup()[0] == 0
    mac.start()
    mac.press_ctrl_c()
    assert mac.ended() == 0 and "Đã dừng worker" in mac.said and not mac.server.called("osascript")


def test_ctrl_c_lets_the_file_finish_and_the_second_one_does_not(mac: Mac) -> None:
    assert mac.setup()[0] == 0
    (mac.home / "reading").touch()
    mac.start()
    mac.press_ctrl_c()
    wait_for(lambda: "đọc nốt" in mac.said)
    time.sleep(1.5)
    assert alive(int((mac.home / "ssh.pid").read_text()))  # the result still has to get to the server
    (mac.home / "reading").unlink()
    assert mac.ended() == 0 and "worker ended by itself" in mac.said

    (mac.home / "worker-env").unlink()
    (mac.home / "reading").touch()
    mac.start()
    mac.press_ctrl_c()
    wait_for(lambda: "đọc nốt" in mac.said)
    mac.press_ctrl_c()
    assert mac.ended() == 130 and "15 phút" in mac.said and "worker ended by itself" not in mac.said


def test_a_lost_connection_is_made_again_and_the_worker_stays(mac: Mac) -> None:
    fast = {"PATH": f"{mac.home / 'fast'}:{mac.server.env['PATH']}"}
    (mac.home / "fast").mkdir()
    (mac.home / "fast/sleep").write_text('#!/bin/sh\n[ "$1" = 10 ] || exec /bin/sleep "$1"\n')
    (mac.home / "fast/sleep").chmod(0o755)
    assert mac.setup()[0] == 0
    mac.start(**fast)
    first, worker_pid = (mac.home / "ssh.pid").read_text(), (mac.home / "worker.pid").read_text()
    (mac.home / "cut").touch()
    wait_for(lambda: "Mất kết nối" in mac.said)
    (mac.home / "cut").unlink()
    wait_for(lambda: "Đã nối lại" in mac.said)
    assert (mac.home / "ssh.pid").read_text() != first
    assert (mac.home / "worker.pid").read_text() == worker_pid and alive(int(worker_pid))

    # The key was taken away: asking again and again would only get this address blocked.
    (mac.home / "no").write_text("Permission denied (publickey).")
    (mac.home / "cut").touch()
    assert mac.ended() != 0 and "không còn nhận kết nối" in mac.said
    wait_for(lambda: mac.server.called("osascript"))


def test_a_worker_that_ends_by_itself_is_not_quiet(mac: Mac) -> None:
    assert mac.setup()[0] == 0
    mac.start()
    (mac.home / "crash").touch()
    assert mac.ended() != 0 and "worker tự dừng (mã 3)" in mac.said
    wait_for(lambda: mac.server.called("osascript"))


@pytest.mark.parametrize(
    ("name", "content", "said"),
    [
        ("no", "Permission denied (publickey)", "không nối được tới máy chủ"),
        ("version", "ref: refs/heads/main", "chưa có bản nào chạy tốt"),
        ("bad", "database (OperationalError)", "không mở được: database (OperationalError)"),
    ],
)
def test_the_worker_does_not_start_when_the_server_is_not_there(
    mac: Mac, name: str, content: str, said: str
) -> None:
    assert mac.setup()[0] == 0
    (mac.home / name).write_text(content)
    code, out = mac.server.run("worker.sh")
    assert code != 0 and said in out
    assert not (mac.home / "worker.pid").exists()


def test_the_worker_names_what_is_missing_on_the_mac(mac: Mac) -> None:
    code, out = mac.server.run("worker.sh")
    assert code != 0 and "--setup" in out
    assert mac.setup()[0] == 0
    good = mac.settings.read_text()
    mac.settings.write_text(good.replace(VALUES["S3_SECRET_KEY"], "zorb").replace(GEMINI, ""))
    code, out = mac.server.run("worker.sh")
    assert code != 0 and "S3_SECRET_KEY, GEMINI_API_KEY" in out and "zorb" not in out
    mac.settings.write_text(good)
    shutil.rmtree(mac.server.repo / "DEV/ocr/home")
    code, out = mac.server.run("worker.sh")
    assert code != 0 and "MinerU" in out and out.startswith("Worker nối tới TRANG THẬT")
    assert not mac.server.called("ssh")


def on_github(mac: Mac, path: str) -> str:
    return mac.server.release(path, path)


def test_the_worker_starts_only_with_code_that_knows_the_database_of_the_server(mac: Mac) -> None:
    assert mac.setup()[0] == 0
    # The server is ahead by a change of the pages: fine. The Mac had not heard of that version.
    (mac.home / "version").write_text(on_github(mac, "DEV/frontend/a.ts"))
    mac.start()
    assert "CHÚ Ý: hai bản khác nhau" in mac.said
    mac.press_ctrl_c()
    assert mac.ended() == 0
    (mac.home / "worker.pid").unlink()

    # Ahead by a migration.
    new = on_github(mac, f"{MIGRATIONS}/0099_zorb.sql")
    (mac.home / "version").write_text(new)
    code, out = mac.server.run("worker.sh")
    assert code != 0 and "git switch main && git pull" in out and new[:7] in out
    # Behind by one, for example after a rollback.
    mac.server.git("pull", "-q")
    (mac.home / "version").write_text(mac.server.first)
    code, out = mac.server.run("worker.sh")
    assert code != 0 and "Máy Mac đang mới hơn" in out and "git switch" not in out
    # A version whose database the server cannot tell.
    (mac.home / "version").write_text("0" * 40)
    code, out = mac.server.run("worker.sh")
    assert code != 0 and "chưa có bản nào chạy tốt" in out
    assert not (mac.home / "worker.pid").exists()


def test_the_worker_runs_no_code_that_is_not_merged(mac: Mac) -> None:
    assert mac.setup()[0] == 0
    draft = mac.server.repo / "DEV/backend/npa_api/zorb.py"
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text("x = 1\n")
    code, out = mac.server.run("worker.sh")
    assert code != 0 and "đang sửa dở" in out
    mac.server.git("add", "-A")
    mac.server.git("commit", "-qm", "draft")
    code, out = mac.server.run("worker.sh")
    assert code != 0 and "chưa được merge" in out and "git switch main && git pull" in out
    assert not (mac.home / "worker.pid").exists()


def test_a_running_worker_follows_the_updates_of_the_server(mac: Mac) -> None:
    assert mac.setup()[0] == 0
    (mac.home / "reading").touch()
    mac.start()
    page = on_github(mac, "DEV/frontend/a.ts")
    (mac.home / "version").write_text(page)
    wait_for(lambda: f"chuyển sang bản {page[:7]}" in mac.said)
    # Whatever this folder is on now, the worker still has the code it started with.
    migration = on_github(mac, f"{MIGRATIONS}/0099_zorb.sql")
    mac.server.git("pull", "-q")
    (mac.home / "version").write_text(migration)
    assert mac.ended() != 0  # at once: the file it is reading would be written into other tables
    assert "worker ended by itself" not in mac.said and "worker không được ghi vào" in mac.said
    assert "git switch main && git pull" in mac.said
    wait_for(lambda: mac.server.called("osascript"))


FAST = '#!/bin/sh\n[ "$1" = 10 ] || exec /bin/sleep "$1"\n'  # no wait between two tries of the tunnel


@pytest.fixture
def quick(mac: Mac) -> Mac:
    (mac.home / "bin/sleep").write_text(FAST)
    assert mac.setup()[0] == 0
    return mac


def cut(mac: Mac, seen: str) -> None:
    (mac.home / "cut").touch()
    wait_for(lambda: "Mất kết nối" in mac.said)
    (mac.home / "opened").unlink()
    (mac.home / "cut").unlink()
    if seen:
        wait_for(lambda: seen in mac.said)


def test_after_a_lost_connection_the_versions_are_compared_before_the_ports_open(quick: Mac) -> None:
    """Without the ports the worker cannot take a job."""
    quick.start(VERSION_EVERY="3600")
    assert (quick.home / "opened").read_text().count("-L 127.0.0.1:") == 2
    cut(quick, "Đã nối lại")
    assert (quick.home / "opened").exists()
    # The usual case: the lid is closed, a migration is merged and put on, the lid is opened.
    (quick.home / "version").write_text(on_github(quick, f"{MIGRATIONS}/0099_zorb.sql"))
    (quick.home / "said").write_text("")
    cut(quick, "")
    assert quick.ended() != 0 and "worker không được ghi vào" in quick.said and "Đã nối lại" not in quick.said
    assert not (quick.home / "opened").exists()


def test_without_github_the_worker_still_knows_whether_the_database_changed(quick: Mac) -> None:
    quick.start()
    page = on_github(quick, "DEV/frontend/a.ts")
    migration = on_github(quick, f"{MIGRATIONS}/0099_zorb.sql")
    quick.server.git("remote", "set-url", "origin", "/nowhere")
    (quick.home / "version").write_text(page)
    wait_for(lambda: f"chuyển sang bản {page[:7]}" in quick.said)
    (quick.home / "version").write_text(migration)
    assert quick.ended() != 0 and "git switch main && git pull" in quick.said


@pytest.mark.parametrize("lost", [False, True])
def test_a_worker_that_cannot_learn_the_version_says_so_and_stops(quick: Mac, lost: bool) -> None:
    quick.start(UNSURE_FOR="4")
    (quick.home / "silent").touch()
    if lost:
        cut(quick, "")
    wait_for(lambda: "Chưa hỏi được máy chủ" in quick.said)
    assert quick.process and quick.process.poll() is None  # one missed answer is not enough
    assert quick.ended() != 0 and "không biết database" in quick.said
    assert quick.said.count("Chưa hỏi được máy chủ") == 1 and (quick.home / "opened").exists() != lost


def test_busy_ports_on_the_mac_are_named_with_a_way_to_find_who_has_them(quick: Mac) -> None:
    (quick.home / "busy").touch()
    code, out = quick.server.run("worker.sh")
    assert code != 0 and "lsof" in out and not (quick.home / "worker.pid").exists()


def test_a_killed_script_leaves_no_worker_and_no_tunnel(quick: Mac) -> None:
    quick.start()
    assert quick.process
    quick.process.kill()
    quick.process.wait()  # as the shell in the window does
    quick.ended_soon()
    [folder] = set(re.findall(r"ControlPath=(\S+)/s", quick.server.calls.read_text()))
    wait_for(lambda: not Path(folder).exists())


def test_worker_setup_says_when_the_server_does_not_tell_its_version(mac: Mac) -> None:
    (mac.home / "version").write_text("ref: refs/heads/main")
    code, out = mac.setup()
    assert code != 0 and "XONG" not in out and "chmod" in out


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


# ---- #365: Docker Compose 5.3.1 and worker profile ----

# Stand-in for Docker Compose 5.3.1: fails `up --wait` with `panxg is missing dependency worker` when
# `worker` is active with `replicas: 0`, and leaves an inactive-profile worker on `up --remove-orphans`.
COMPOSE_5_3_1 = r"""#!/usr/bin/env python3
import os, re, sys
from pathlib import Path

args = sys.argv[1:]
with open(os.environ["CALLS"], "a") as f:
    f.write("docker " + " ".join(args) + "\n")

if not args or args[0] != "compose":
    if args[:2] == ["volume", "inspect"]:
        sys.exit(1)
    sys.exit(0)

# Parse compose options before the subcommand.
i, compose_file, project = 1, "compose.yml", os.environ.get("COMPOSE_PROJECT_NAME", "panxg")
profiles = {p for p in os.environ.get("COMPOSE_PROFILES", "").split(",") if p}
while i < len(args) and args[i].startswith("-"):
    if args[i] == "-f":
        compose_file, i = args[i + 1], i + 2
    elif args[i] == "-p":
        project, i = args[i + 1], i + 2
    elif args[i] == "--profile":
        profiles.add(args[i + 1])
        i += 2
    else:
        i += 1
sub, rest = (args[i], args[i + 1:]) if i < len(args) else ("", [])
state_file = Path(os.environ["WORKER_STATE"] + f".{project}")


def env_val(name: str) -> str:
    if name in os.environ:
        return os.environ[name]
    env_file = os.environ.get("COMPOSE_ENV_FILES", ".env")
    if env_file != "/dev/null" and Path(env_file).is_file():
        for line in Path(env_file).read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1]
    return ""


def worker_block() -> str:
    text = Path(compose_file).read_text() if Path(compose_file).is_file() else ""
    m = re.search(r"^  worker:\n((?:    .*\n|\n)*)", text, re.MULTILINE)
    return m.group(1) if m else ""


block = worker_block()
has_worker = bool(block)
has_profile = bool(re.search(r"^\s+profiles:\s*\[.*worker.*\]", block, re.MULTILINE))
worker_active = has_worker and (not has_profile or "worker" in profiles)

if sub == "up":
    # Non-option args after `up` are explicit service names (e.g. `db minio`).
    explicit = []
    j = 0
    while j < len(rest):
        if rest[j] in ("--wait-timeout",):
            j += 2
        elif rest[j].startswith("-"):
            j += 1
        else:
            explicit.append(rest[j])
            j += 1
    if "--wait" in rest and not explicit and worker_active:
        m = re.search(r"^\s+replicas:\s*(\S+)", block, re.MULTILINE)
        if m:
            raw = m.group(1)
            both = bool(env_val("GEMINI_API_KEY") and env_val("READER_DB_PASSWORD"))
            replicas = 0 if (raw == "0" or (raw.startswith("0${") and not both)) else 1
            if replicas == 0:
                print(f"{project} is missing dependency worker", file=sys.stderr)
                sys.exit(1)
    if not explicit:
        if worker_active:
            state_file.write_text("running")
        elif not has_worker and "--remove-orphans" in rest and state_file.exists():
            state_file.unlink()
elif sub == "stop" and "worker" in rest:
    if state_file.exists():
        state_file.write_text("stopped")
elif sub == "rm" and "worker" in rest:
    if state_file.exists():
        state_file.unlink()
elif sub == "down":
    if state_file.exists():
        state_file.unlink()
elif sub == "ps":
    if "api" in rest:
        print("c1")
    elif "worker" in rest and state_file.exists() and state_file.read_text() == "running":
        print("c2")
elif sub == "exec":
    if "psql" in rest:
        if "-c" in rest:
            sql = rest[rest.index("-c") + 1]
            if "json_build_object" in sql:
                print('{"test_assets" : 0}')
            elif "select sha256" in sql:
                pass
            else:
                print("0")
        else:
            sys.stdin.read()
    elif "python" in rest:
        print("0 file đúng")
"""


def make_restore_backup(folder: Path) -> Path:
    copy = folder / "20261231T000000Z"
    copy.mkdir(parents=True)
    (copy / "db.dump").write_text("dump")
    (copy / "roles.sql").write_text("CREATE ROLE npa_app;\n")
    (copy / "manifest.json").write_text(
        '{\n  "created_at": "2026-12-31T00:00:00Z",\n  "commit": "abc1234",\n'
        '  "counts": {"test_assets" : 0}\n}\n'
    )
    sums = [
        f"{hashlib.sha256((copy / name).read_bytes()).hexdigest()}  {name}\n"
        for name in ("db.dump", "roles.sql", "manifest.json")
    ]
    (copy / "SHA256SUMS").write_text("".join(sums))
    return copy


def compose_531_server(tmp_path: Path) -> tuple[Server, Path]:
    srv = Server(tmp_path)
    docker = tmp_path / "bin" / "docker"
    docker.write_text(COMPOSE_5_3_1)
    docker.chmod(0o755)
    # Put real restore.sh and restore-drill.sh + RLS-printing smoke.sh into origin so git stays clean.
    shutil.copy(DEPLOY / "restore.sh", srv.origin / "DEV" / "deploy" / "restore.sh")
    shutil.copy(DEPLOY / "restore-drill.sh", srv.origin / "DEV" / "deploy" / "restore-drill.sh")
    (srv.origin / "DEV" / "deploy" / "smoke.sh").write_text(
        "#!/bin/sh\necho 'ĐẠT        API nối bằng npa_app, không đọc được dòng nào khi chưa có danh tính'\n"
    )
    (srv.origin / "DEV" / "deploy" / "smoke.sh").chmod(0o755)
    srv.git("add", "-A", at=srv.origin)
    srv.git("commit", "-qm", "real restore scripts", at=srv.origin)
    srv.git("pull", "-q", "origin", "main")
    srv.first = srv.version
    (srv.deploy / ".good").write_text(srv.first)
    state = tmp_path / "worker-state"
    srv.env["WORKER_STATE"] = str(state)
    return srv, state


def worker_state(state: Path, project: str = "panxg") -> str:
    p = Path(f"{state}.{project}")
    return p.read_text() if p.exists() else "absent"


def test_compose_531_reproduces_zero_replicas_failure(tmp_path: Path) -> None:
    """Proves the Compose 5.3.1 stand-in catches the old `replicas: 0` bug."""
    srv, _ = compose_531_server(tmp_path)
    old_compose = (DEPLOY / "compose.yml").read_text().replace(
        '    profiles: ["worker"]\n', ""
    ).replace(
        "    deploy:\n      resources:",
        "    deploy:\n      replicas: 0${GEMINI_API_KEY:+${READER_DB_PASSWORD:+1}}\n      resources:",
    )
    srv.release(old_compose, "DEV/deploy/compose.yml")
    code, out = srv.run("update.sh")
    assert code != 0 and "panxg is missing dependency worker" in out and "bản mới không khỏe" in out


def test_compose_531_without_gemini_key_succeeds_across_all_deploy_scripts(tmp_path: Path) -> None:
    """AC 1: setup.sh, update.sh, rollback.sh, restore.sh and restore-drill.sh succeed with no worker."""
    srv, state = compose_531_server(tmp_path)
    backup = make_restore_backup(tmp_path / "backups")

    code, out = srv.run("setup.sh", typed="thi.test.local\n\n")
    assert code == 0 and worker_state(state) == "absent", out

    srv.release("second")
    code, out = srv.run("update.sh")
    assert code == 0 and worker_state(state) == "absent", out

    code, out = srv.run("rollback.sh")
    assert code == 0 and worker_state(state) == "absent", out

    code, out = srv.run("restore.sh", str(backup))
    assert code == 0 and worker_state(state) == "absent", out

    # Even when the live server's .env has a Gemini key, restore-drill.sh must not start a worker.
    (srv.deploy / ".env").write_text(
        (srv.deploy / ".env").read_text() + "GEMINI_API_KEY=live-key\nREADER_DB_PASSWORD=" + "e5" * 24 + "\n"
    )
    code, out = srv.run("restore-drill.sh", str(backup))
    assert code == 0 and "ĐẠT:" in out and worker_state(state, "panxg-drill") == "absent", out


def test_compose_531_with_gemini_key_runs_worker_across_install_upgrade_and_restore(
    tmp_path: Path,
) -> None:
    """AC 2: with GEMINI_API_KEY, worker runs on setup, upgrade from old worker, rollback and restore."""
    srv, state = compose_531_server(tmp_path)
    backup = make_restore_backup(tmp_path / "backups")

    code, out = srv.at_a_terminal(
        "setup.sh",
        {"Tên miền": "thi.test.local", "Google Client ID": "", "Gmail": "", "Khóa Gemini": "AIza-test-key"},
    )
    assert code == 0 and worker_state(state) == "running", out

    # Upgrade while an older version's worker is already running.
    srv.release("second")
    code, out = srv.run("update.sh")
    assert code == 0 and worker_state(state) == "running", out

    code, out = srv.run("rollback.sh")
    assert code == 0 and worker_state(state) == "running", out

    code, out = srv.run("restore.sh", str(backup))
    assert code == 0 and worker_state(state) == "running", out


@pytest.mark.parametrize("command", ["setup.sh", "update.sh"])
def test_compose_531_removing_gemini_key_removes_old_worker(tmp_path: Path, command: str) -> None:
    """AC 3: removing GEMINI_API_KEY and running setup.sh or update.sh stops and removes the old worker."""
    srv, state = compose_531_server(tmp_path)
    code, out = srv.at_a_terminal(
        "setup.sh",
        {"Tên miền": "thi.test.local", "Google Client ID": "", "Gmail": "", "Khóa Gemini": "AIza-test-key"},
    )
    assert code == 0 and worker_state(state) == "running", out

    # Remove GEMINI_API_KEY from deploy/.env, as HUONG_DAN.md instructs.
    env_path = srv.deploy / ".env"
    kept = [line for line in env_path.read_text().splitlines() if not line.startswith("GEMINI_API_KEY=")]
    env_path.write_text("\n".join(kept) + "\n")
    if command == "update.sh":
        srv.release("second")
        code, out = srv.run("update.sh")
    else:
        code, out = srv.run("setup.sh", typed="\n\n")
    assert code == 0 and worker_state(state) == "absent", out
