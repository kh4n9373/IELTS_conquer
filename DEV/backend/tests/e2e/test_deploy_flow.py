"""deploy/compose.yml for real: builds the images, runs a throwaway copy on its own ports, then removes it.

Every name, password and page is invented. The tests share one copy and run in this order."""

import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import signal
import ssl
import stat
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import test_m1
import test_m3_flow
import test_m3_room
import test_manual_flow
from fakes import make_pdf
from playwright.sync_api import Browser, Page, expect, sync_playwright
from ports import pick_free_port
from test_m1 import PASSWORD, complete_setup, finish_student_setup, login
from test_m2 import DARK_PIXELS
from test_m3_flow import COURSE_SIZES, publish
from test_m3_room import api, enter_room, field
from test_manual_flow import expect_saved, new_test, options

pytestmark = pytest.mark.deploy
DEPLOY = Path(__file__).parents[3] / "deploy"
PROJECT = f"panxg-try-{secrets.token_hex(3)}"
MB30 = 30 * 1024 * 1024
ADMIN, TEACHER, STUDENT = "admin@test.local", "lan@test.local", "minh@test.local"
STUDENT_PASSWORD = "student-password-1"
TIMEOUT = """#!/usr/bin/perl
splice @ARGV, 0, 3;
my $seconds = shift;
my $command = fork // die;
exec @ARGV unless $command;
$SIG{ALRM} = sub { kill 15, $command; $SIG{ALRM} = sub { kill 9, $command }; alarm 10 };
alarm $seconds;
1 while waitpid($command, 0) != $command;
exit($? ? 1 : 0);
"""


class Copy:
    def __init__(self, folder: Path) -> None:
        ports = [pick_free_port() for _ in range(4)]
        self.url = f"https://localhost:{ports[0]}"
        self.http = f"http://localhost:{ports[1]}"
        names = ("POSTGRES_PASSWORD", "APP_DB_PASSWORD", "S3_ACCESS_KEY", "S3_SECRET_KEY")
        self.secrets = {name: secrets.token_hex(24) for name in names}
        self.settings = {
            "SITE_ADDRESS": "localhost",
            "PUBLIC_URL": self.url,
            "HTTPS_PORT": str(ports[0]),
            "HTTP_PORT": str(ports[1]),
            "DB_LOCAL_PORT": str(ports[2]),
            "S3_LOCAL_PORT": str(ports[3]),
            **self.secrets,
        }
        env_file = folder / "copy.env"
        env_file.write_text("".join(f"{k}={v}\n" for k, v in self.settings.items()))
        env_file.chmod(0o600)
        self.env = {k: v for k, v in os.environ.items() if k not in self.settings}
        self.env |= {"COMPOSE_PROJECT_NAME": PROJECT, "COMPOSE_ENV_FILES": str(env_file)}
        self.code = self.class_id = self.cookie = ""

    def run(
        self, *args: str, ok: bool = True, stdin: str = "", env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["docker", "compose", "-f", str(DEPLOY / "compose.yml"), *args],
            env=self.env | (env or {}), input=stdin, capture_output=True, text=True, timeout=900,
        )  # fmt: skip
        assert not ok or result.returncode == 0, result.stdout[-2000:] + result.stderr[-3000:]
        return result

    def up(self) -> None:
        self.run("up", "-d", "--wait")

    def sql(self, statement: str, ok: bool = True) -> subprocess.CompletedProcess[str]:
        """As the owner, inside the database container. Only to arrange what no screen can do yet."""
        command = ("exec", "-T", "db", "psql", "-qtAv", "ON_ERROR_STOP=1", "-U", "npa_owner", "-d", "npa")
        return self.run(*command, stdin=statement, ok=ok)

    def python(self, code: str, *service: str) -> str:
        where = service or ("exec", "-T", "api")
        return self.run(*where, "python", "-", stdin=code).stdout.strip()

    def logs(self, *services: str) -> str:
        return self.run("logs", "--no-color", *services).stdout

    def state(self, service: str) -> str:
        out = self.run("ps", "-a", "--format", "json", service).stdout.strip()
        return str(json.loads(out)["State"]) if out else "absent"

    def health(self) -> tuple[int, float]:
        started = time.monotonic()
        code = subprocess.run(
            ["curl", "-sk", "-m", "20", "-o", "/dev/null", "-w", "%{http_code}", f"{self.url}/api/health"],
            capture_output=True, text=True,
        ).stdout  # fmt: skip
        return int(code), time.monotonic() - started

    def wait_healthy(self, seconds: float = 90) -> None:
        deadline = time.monotonic() + seconds
        while self.health()[0] != 200:
            assert time.monotonic() < deadline, "the copy did not come back"
            time.sleep(1)


@pytest.fixture(scope="module")
def copy(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Copy]:
    made = Copy(tmp_path_factory.mktemp("deploy"))
    for module in (test_m1, test_m3_room, test_m3_flow, test_manual_flow):
        module.WEB_URL = made.url  # the shared browser steps open this copy
    try:
        made.run("build")
        made.up()
        password = {"ADMIN_EMAIL": ADMIN, "ADMIN_PASSWORD": PASSWORD}
        made.run(
            "run", "--rm", "-T", "-e", "ADMIN_EMAIL", "-e", "ADMIN_PASSWORD", "migrate", "npa-create-admin",
            env=password,
        )  # fmt: skip
        yield made
    finally:
        made.run("down", "-v", "--rmi", "local", "--remove-orphans", ok=False)


@pytest.fixture(scope="module")
def browser(copy: Copy) -> Iterator[Browser]:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


def new_page(browser: Browser) -> Page:
    return browser.new_context(ignore_https_errors=True).new_page()


def signed_in(browser: Browser, email: str, password: str = PASSWORD) -> Page:
    page = new_page(browser)
    login(page, email, password)
    expect(page).not_to_have_url(re.compile("/login"))
    return page


def fetch_status(page: Page, url: str, method: str = "GET") -> int:
    status: int = page.evaluate("async ([u, m]) => (await fetch(u, {method: m})).status", [url, method])
    return status


def test_settings_that_are_examples_or_do_not_fit_stop_the_start(copy: Copy) -> None:
    def refused(**changed: str) -> str:
        result = copy.run("run", "--rm", "-T", "check-settings", ok=False, env=changed)
        assert result.returncode != 0
        assert not any(secret in result.stderr for secret in copy.secrets.values())
        return result.stderr

    assert "POSTGRES_PASSWORD must come from: openssl" in refused(POSTGRES_PASSWORD="change-me")
    assert "S3_SECRET_KEY must come from: openssl" in refused(S3_SECRET_KEY="short")
    assert "must differ" in refused(APP_DB_PASSWORD=copy.secrets["POSTGRES_PASSWORD"])
    assert f"PUBLIC_URL must be {copy.url}" in refused(PUBLIC_URL="http://localhost:5173")


# ---- backup.sh, restore.sh, restore-drill.sh ----


def script(copy: Copy, name: str, *args: str, **env: str) -> tuple[int, str]:
    done = subprocess.run(
        [str(DEPLOY / name), *args],
        env=copy.env | env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900,
    )  # fmt: skip
    return done.returncode, done.stdout


def back_up(copy: Copy, folder: Path) -> Path:
    code, out = script(copy, "backup.sh", BACKUP_DIR=str(folder))
    assert code == 0, out
    return max(folder.glob("2*Z"))


def drill(copy: Copy, *args: str) -> tuple[int, str]:
    code, out = script(copy, "restore-drill.sh", *args)
    print(out)
    # Only the last line is the answer, and it never says one thing while the exit code says another.
    assert re.search(r"^ĐẠT: ", out, re.MULTILINE) if code == 0 else "\nĐẠT: " not in out
    assert "--keep" in args or not left_of_the_drill()
    return code, out


def left_of_the_drill() -> str:
    mine = ["--filter", "label=com.docker.compose.project=panxg-drill"]
    return "".join(
        subprocess.run(["docker", *what, *mine], capture_output=True, text=True, check=True).stdout
        for what in (["ps", "-aq"], ["volume", "ls", "-q"], ["network", "ls", "-q"])
    )


def test_a_backup_of_the_first_day_without_any_file_can_be_restored(copy: Copy, tmp_path: Path) -> None:
    code, out = drill(copy, str(back_up(copy, tmp_path / "panxg")))
    assert code == 0 and "0 file đúng" in out


def test_a_whole_round_over_https(copy: Copy, browser: Browser) -> None:
    admin = signed_in(browser, ADMIN)
    [cookie] = [c for c in admin.context.cookies() if c["name"] == "npa_session"]
    assert cookie["secure"] and cookie["httpOnly"]
    copy.cookie = cookie["value"]
    admin.get_by_label("Họ tên").fill("Cô Lan")
    admin.get_by_label("Email").fill(TEACHER)
    with admin.expect_response(lambda r: r.url.endswith("/api/admin/teachers") and r.status == 201):
        admin.get_by_role("button", name="Tạo tài khoản").click()
    # Without mail this teacher can only use Google, which a test cannot: the password is set here.
    code = f"from npa_api.identity.domain.passwords import hash_password; print(hash_password({PASSWORD!r}))"
    copy.sql(f"update users set password_hash = '{copy.python(code)}' where email = '{TEACHER}'")

    teacher = signed_in(browser, TEACHER)
    complete_setup(teacher, "teacher")
    teacher.get_by_label("Tên lớp").fill("IELTS Reading K1")
    teacher.get_by_role("button", name="Tạo lớp").click()
    teacher.get_by_role("link", name="IELTS Reading K1").click()
    teacher.get_by_role("button", name="Tạo mã mời 14 ngày").click()
    expect(teacher.locator(".code").first).to_have_text(re.compile(r"^\s*[A-Z2-9]{8}\s*$"))
    copy.code = (teacher.locator(".code").first.text_content() or "").strip()
    copy.class_id = teacher.url.rsplit("/", 1)[-1]

    student = new_page(browser)
    student.goto(f"{copy.url}/join/{copy.code}")
    student.get_by_label("Từ 18 tuổi trở lên").check()
    student.get_by_label("Họ tên").fill("Minh")
    student.get_by_role("textbox", name="Email").fill(STUDENT)
    student.get_by_label("Mật khẩu", exact=False).first.fill(STUDENT_PASSWORD)
    student.get_by_label(re.compile("Tôi đồng ý xử lý dữ liệu")).check()
    student.get_by_role("button", name="Tạo tài khoản và vào lớp").click()
    finish_student_setup(student)
    expect(student.get_by_role("heading", name="Trang chủ")).to_be_visible()

    tid = new_test(teacher, "Tự soạn", "Đề soạn tay")
    teacher.get_by_role("button", name="Tạo câu").click()
    teacher.get_by_label("Nội dung (bài đọc, đoạn văn…)").fill("Zorbs live in caves.")
    teacher.get_by_role("button", name="Thêm câu hỏi").click()
    q1 = teacher.get_by_role("group", name="Câu hỏi 1")
    q1.get_by_label("Đề câu hỏi").fill("Where do zorbs live?")
    options(q1, "trees", "caves")
    q1.get_by_role("button", name="Chọn B là đáp án đúng").click()
    expect_saved(teacher)
    api(teacher, "POST", f"/api/tests/{tid}/key/review", {"items": [{"number": 1, "answers": ["B"]}]})
    api(teacher, "POST", f"/api/tests/{tid}/publish")
    api(teacher, "POST", "/api/assignments", {
        "testId": tid, "classId": copy.class_id, "opensAt": "2026-01-01T00:00:00Z",
        "dueAt": "2099-01-01T00:00:00Z", "maxAttempts": 1, "mode": "exam",
        "releasePolicy": "after_submit"}, 201)  # fmt: skip

    student.goto(f"{copy.url}/assignments")
    enter_room(student)
    student.get_by_role("radio").nth(1).check()
    expect(student.get_by_role("status").first).to_contain_text("Đã lưu lúc")
    student.reload()
    expect(student.get_by_role("radio").nth(1)).to_be_checked()
    student.get_by_role("button", name="Nộp bài").first.click()
    student.get_by_role("alertdialog").get_by_role("button", name="Nộp bài").click()
    expect(student).to_have_url(re.compile(r"/results/"))
    expect(student.get_by_text(re.compile(r"\b1\s*/\s*1\b")).first).to_be_visible()


def test_new_passwords_are_only_done_when_every_old_one_is_dead(copy: Copy) -> None:
    """The proof in new-passwords.sh, as that script runs it, against the real database and file store."""
    [proof] = re.findall(r"api python -c '(.*?)' <<<", (DEPLOY / "new-passwords.sh").read_text(), re.DOTALL)

    def refused(*alive: str) -> str:
        old = [value if name in alive else secrets.token_hex(24) for name, value in copy.secrets.items()]
        done = copy.run("exec", "-T", "api", "python", "-c", proof, stdin="\n".join(old), ok=False)
        assert (done.returncode == 0) == (not done.stderr), done.stderr
        return done.stderr

    assert not refused()
    assert "npa_owner: mật khẩu cũ vẫn vào được" in refused("POSTGRES_PASSWORD")
    assert "npa_app: mật khẩu cũ vẫn vào được" in refused("APP_DB_PASSWORD")
    assert "kho file: khóa cũ vẫn dùng được" in refused("S3_ACCESS_KEY", "S3_SECRET_KEY")
    copy.run("pause", "db")
    try:
        assert "npa_owner: không kiểm được" in refused()  # no answer proves nothing
    finally:
        copy.run("unpause", "db")
    copy.wait_healthy()


def test_a_pdf_uploaded_in_the_browser_is_shown_to_the_teacher(copy: Copy, browser: Browser) -> None:
    teacher = signed_in(browser, TEACHER)
    tid = new_test(teacher, "Từ đề PDF", "Đề PDF")
    teacher.get_by_label("PDF đề thi").set_input_files(
        {"name": "exam.pdf", "mimeType": "application/pdf", "buffer": make_pdf(2, "Invented passage text")}
    )
    teacher.get_by_role("button", name="Tải lên và xử lý").click()
    expect(teacher.get_by_text("Đang đọc đề và tách câu hỏi")).to_be_visible()
    # No worker runs here. A finished reading opens the editor, which shows the pages.
    copy.sql("update ocr_jobs set state = 'failed', attempts = 3, error_code = 'provider_error'")
    teacher.reload()
    expect(teacher.get_by_text("Trang 1 / 2")).to_be_visible()
    teacher.wait_for_function(f"({DARK_PIXELS})() > 100", timeout=15_000)

    link = api(teacher, "GET", f"/api/tests/{tid}/pdf-url")["url"]
    assert link.startswith(f"{copy.url}/npa-files/tests/")
    assert fetch_status(teacher, link) == 200
    assert fetch_status(teacher, link[:-1] + ("0" if link[-1] != "0" else "1")) == 403
    assert fetch_status(teacher, link.replace("X-Amz-Expires=300", "X-Amz-Expires=9000")) == 403
    assert fetch_status(teacher, link, "PUT") == fetch_status(teacher, link, "DELETE") == 403
    key = link.split("/npa-files/")[1].split("?")[0]
    expired = copy.python(
        "from npa_api.shared.infrastructure.storage import create_store\n"
        f"print(create_store().signed_url({key!r}, 1))"
    )
    time.sleep(2)
    assert fetch_status(teacher, expired) == 403


def test_a_student_sees_the_pdf_in_the_exam_room(copy: Copy, browser: Browser) -> None:
    teacher = signed_in(browser, TEACHER)
    publish(teacher, copy.class_id, sizes=COURSE_SIZES, test_type="course", minutes=30)
    student = signed_in(browser, STUDENT, STUDENT_PASSWORD)
    student.goto(f"{copy.url}/assignments")
    enter_room(student)
    expect(field(student, 1)).to_be_visible()
    student.wait_for_function(f"({DARK_PIXELS})() > 100", timeout=15_000)


# ---- damaged backups and restores ----


@pytest.fixture(scope="module")
def backup(copy: Copy, tmp_path_factory: pytest.TempPathFactory) -> Path:
    # The third file: the answers of a test.
    sha256, size = copy.python(
        "import hashlib, pathlib\n"
        "from npa_api.shared.infrastructure.storage import create_store\n"
        "path = pathlib.Path('/tmp/key.pdf'); path.write_bytes(b'%PDF invented key')\n"
        "create_store().put('tests/zorb/key.pdf', path)\n"
        "print(hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_size)"
    ).split()
    copy.sql("insert into test_assets (test_id, teacher_id, kind, storage_key, sha256, byte_size)"
             f" select id, teacher_id, 'key_source', 'tests/zorb/key.pdf', '{sha256}', {size}"
             " from tests limit 1")  # fmt: skip
    return back_up(copy, tmp_path_factory.mktemp("backup") / "panxg")


@pytest.fixture
def damaged(backup: Path, tmp_path: Path) -> Path:
    """The same backup, for one test to damage."""
    shutil.copytree(backup.parent, tmp_path / "panxg")
    return tmp_path / "panxg" / backup.name


def hash_again(backup: Path) -> None:
    """Makes the list of hashes agree with the damage, so that a later check has to find it."""
    lines = [line.split("  ")[1] for line in (backup / "SHA256SUMS").read_text().splitlines()]
    sums = [f"{hashlib.sha256((backup / name).read_bytes()).hexdigest()}  {name}\n" for name in lines]
    (backup / "SHA256SUMS").write_text("".join(sums))


def test_a_backup_has_everything_and_no_secret(copy: Copy, backup: Path) -> None:
    assert sorted(p.name for p in backup.iterdir()) == [
        "SHA256SUMS", "db.dump", "manifest.json", "roles.sql"]  # fmt: skip
    facts = json.loads((backup / "manifest.json").read_text())
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=DEPLOY, capture_output=True, text=True).stdout
    assert facts["commit"] == head.strip()
    assert len(facts["counts"]) == 13
    assert facts["counts"]["attempts"] == 2 and facts["counts"]["users"] == 3
    assert facts["counts"]["test_assets"] == len(list(backup.parent.glob("files/**/*.pdf"))) == 3
    assert stat.S_IMODE(backup.parent.stat().st_mode) == 0o700

    roles = (backup / "roles.sql").read_text()
    assert "CREATE ROLE npa_app" in roles and "password" not in roles.lower()
    with (backup / "db.dump").open("rb") as dump:
        text = subprocess.run(
            ["docker", "exec", "-i", f"{PROJECT}-db-1", "pg_restore", "-f", "-"],
            stdin=dump, capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
    assert STUDENT in text
    for secret in copy.secrets.values():
        assert secret not in text + roles + (backup / "manifest.json").read_text()


def test_the_14_newest_copies_stay_and_files_are_not_copied_again(copy: Copy, damaged: Path) -> None:
    folder = damaged.parent
    for day in range(1, 17):
        (folder / f"202601{day:02}T193000Z").mkdir()
    before = {p: p.stat().st_ino for p in folder.glob("files/**/*.pdf")}
    newest = back_up(copy, folder)
    assert sorted(p.name for p in folder.glob("2*")) == [
        *(f"202601{day:02}T193000Z" for day in range(5, 17)), damaged.name, newest.name]  # fmt: skip
    assert {p: p.stat().st_ino for p in folder.glob("files/**/*.pdf")} == before


def test_a_backup_that_fails_says_so_and_keeps_the_good_ones(
    copy: Copy, damaged: Path, tmp_path: Path
) -> None:
    folder = damaged.parent
    for day in range(1, 14):
        (folder / f"202601{day:02}T193000Z").mkdir()
    before = sorted(folder.iterdir())

    def refused(said: str, **env: str) -> None:
        code, out = script(copy, "backup.sh", BACKUP_DIR=str(folder), **env)
        assert code != 0 and said in out and "SAO LƯU LỖI" in out and "XONG" not in out, out
        assert sorted(p for p in folder.iterdir() if p.name != ".lock") == before

    pdf = next(folder.glob("files/**/*.pdf"))
    good = pdf.read_bytes()
    pdf.unlink()  # one file to fetch: with every file here already, the file store is not needed
    for service, said in (("db", "database không trả lời"), ("minio", "không chép được file đề")):
        copy.run("stop", service)
        try:
            refused(said)
        finally:
            copy.up()
    # A file store that hangs instead: the backup ends, and so does the container it was waiting for.
    if not shutil.which("timeout"):  # macOS; called as: timeout --foreground -k 10 <seconds> <command>
        (tmp_path / "timeout").write_text(TIMEOUT)
        (tmp_path / "timeout").chmod(0o755)
    copy.run("pause", "minio")
    try:
        started = time.monotonic()
        refused("Dừng vì quá", BACKUP_LIMIT="20", PATH=f"{tmp_path}:{os.environ['PATH']}")
        assert time.monotonic() - started < 90
        ps = ["docker", "ps", "-aq", "--filter", f"name=^{PROJECT}-files$"]
        assert subprocess.check_output(ps, text=True) == ""
    finally:
        copy.run("unpause", "minio")
    pdf.write_bytes(good)
    # Damaged here since the last night: the copy that names it must not count as good.
    pdf.write_bytes(b"damaged")
    refused(pdf.name)
    pdf.unlink()  # what the message says to do
    back_up(copy, folder)


def test_a_backup_inside_a_git_repository_is_refused(copy: Copy, tmp_path: Path) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "link").symlink_to(tmp_path / "repo")
    for folder in (tmp_path / "repo" / "a" / "b", tmp_path / "link" / "a", DEPLOY / "sao-luu"):
        code, out = script(copy, "backup.sh", BACKUP_DIR=str(folder))
        assert code != 0 and "nằm trong repo Git" in out
        assert not folder.exists()


def test_the_drill_passes_and_leaves_the_running_copy_alone(copy: Copy, backup: Path) -> None:
    def running() -> str:
        return copy.run("ps", "-aq", "--no-trunc").stdout + copy.sql("select count(*) from audit_log").stdout

    before = running()
    code, out = drill(copy, str(backup))
    assert code == 0, out
    assert "3 file đúng" in out and "KHÔNG ĐẠT" not in out and STUDENT not in out
    assert running() == before and copy.health()[0] == 200


def test_the_drill_fails_on_a_backup_with_a_missing_or_changed_part(copy: Copy, damaged: Path) -> None:
    pdf, dump, sums = next(damaged.parent.glob("files/**/*.pdf")), damaged / "db.dump", damaged / "SHA256SUMS"

    def damage(path: Path, content: bytes | None, said: str) -> None:
        good = path.read_bytes()
        path.unlink()
        if content is not None:
            path.write_bytes(content)
        code, out = drill(copy, str(damaged))
        assert code != 0 and said in out and out.splitlines()[-1].startswith("KHÔNG ĐẠT"), out
        path.write_bytes(good)

    damage(pdf, None, pdf.name)
    damage(pdf, pdf.read_bytes()[:-1] + b"x", pdf.name)
    damage(dump, dump.read_bytes()[:-1000], "db.dump: FAILED")
    damage(dump, None, "db.dump")
    damage(damaged / "roles.sql", b"", "roles.sql: FAILED")
    damage(sums, b"".join(sums.read_bytes().splitlines(keepends=True)[:-1]), "danh sách có 2 file đề")
    damage(sums, None, "SHA256SUMS")
    partial = damaged.rename(damaged.with_name(damaged.name + ".partial"))
    code, out = drill(copy, str(partial))
    assert code != 0 and "không phải một bản sao lưu đã xong" in out


@pytest.mark.parametrize("cut", [0.5, 0.98])
def test_the_drill_fails_on_a_cut_dump_even_when_the_hashes_agree(
    copy: Copy, damaged: Path, cut: float
) -> None:
    dump = (damaged / "db.dump").read_bytes()
    (damaged / "db.dump").write_bytes(dump[: int(len(dump) * cut)])
    hash_again(damaged)
    code, out = drill(copy, str(damaged))
    assert code != 0 and "không khôi phục được database" in out


def test_the_drill_compares_the_rows_with_the_time_of_the_backup(copy: Copy, damaged: Path) -> None:
    manifest = damaged / "manifest.json"
    manifest.write_text(manifest.read_text().replace('"attempts" : 2', '"attempts" : 3'))
    hash_again(damaged)
    code, out = drill(copy, str(damaged))
    assert code != 0 and "số dòng không khớp" in out


def test_the_drill_compares_the_files_with_the_restored_database(copy: Copy, damaged: Path) -> None:
    longer, changed, _ = damaged.parent.glob("files/**/*.pdf")
    longer.write_bytes(longer.read_bytes() + b"x")
    changed.write_bytes(changed.read_bytes()[:-1] + b"x")
    hash_again(damaged)
    code, out = drill(copy, str(damaged))
    assert code != 0 and "1 file đúng" in out and "có file đề thiếu hoặc sai" in out
    assert f"{longer.name}: sai kích thước" in out and f"{changed.name}: sai mã băm" in out


def test_the_drill_fails_when_rows_can_be_read_without_an_identity(copy: Copy, tmp_path: Path) -> None:
    copy.sql("create policy zorb on users for select to npa_app using (true)")
    copy.sql("grant select on users to npa_app")
    try:
        code, out = drill(copy, str(back_up(copy, tmp_path / "open")))
    finally:
        copy.sql("drop policy zorb on users; revoke select on users from npa_app")
    assert code != 0 and "npa_app public.users" in out


def test_the_drill_fails_when_the_restored_api_is_not_healthy(copy: Copy, tmp_path: Path) -> None:
    copy.sql("delete from schema_migrations where name like '0001%'")  # the restored copy runs it again
    try:
        code, out = drill(copy, str(back_up(copy, tmp_path / "sick")))
    finally:
        copy.sql("insert into schema_migrations (name) values ('0001_foundation.sql')")
    assert code != 0 and "chưa chạy được" in out


def test_a_drill_that_is_stopped_removes_only_its_own_copy(copy: Copy, backup: Path) -> None:
    for sign in (signal.SIGINT, signal.SIGTERM):
        running = subprocess.Popen(
            [str(DEPLOY / "restore-drill.sh"), str(backup)],
            env=copy.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
        )  # fmt: skip
        while not left_of_the_drill():
            time.sleep(0.2)
        os.killpg(running.pid, sign)
        out = running.communicate(timeout=120)[0]
        assert running.returncode != 0 and out.splitlines()[-1].startswith("KHÔNG ĐẠT"), out
        assert not left_of_the_drill()
    assert copy.health()[0] == 200


def test_a_kept_drill_shows_a_graded_attempt_and_goes_away_on_request(
    copy: Copy, browser: Browser, backup: Path
) -> None:
    try:
        code, out = drill(copy, "--keep", str(backup))
        assert code == 0 and "https://localhost:18443" in out
        ports = subprocess.run(
            ["docker", "port", "panxg-drill-web-1"], capture_output=True, text=True, check=True
        ).stdout
        assert all("-> 127.0.0.1:" in line for line in ports.splitlines()) and ports
        # A session that was valid at the time of the backup, and still is on the running copy.
        for site, answer in ((copy.url, 200), ("https://localhost:18443", 401)):
            context = browser.new_context(ignore_https_errors=True)
            context.add_cookies([{"name": "npa_session", "value": copy.cookie, "url": site}])
            assert context.request.get(f"{site}/api/admin/teachers").status == answer
        page = new_page(browser)
        page.goto("https://localhost:18443/login")
        page.get_by_label("Email").fill(STUDENT)
        page.get_by_label("Mật khẩu").first.fill(STUDENT_PASSWORD)
        page.get_by_role("button", name="Đăng nhập").first.click()
        expect(page).not_to_have_url(re.compile("/login"))
        done = copy.sql("select id from attempts where status <> 'in_progress' limit 1").stdout.strip()
        page.goto(f"https://localhost:18443/results/{done}")
        expect(page.get_by_text(re.compile(r"\b1\s*/\s*1\b")).first).to_be_visible()
    finally:
        assert script(copy, "restore-drill.sh", "--clean")[0] == 0
    assert not left_of_the_drill()


def test_restore_refuses_a_copy_that_has_data(copy: Copy, backup: Path) -> None:
    before = copy.run("ps", "-aq", "--no-trunc").stdout
    code, out = script(copy, "restore.sh", "--project", PROJECT, str(backup))
    assert code != 0 and "đã có dữ liệu" in out
    assert copy.run("ps", "-aq", "--no-trunc").stdout == before
    assert copy.sql("select count(*) from users").stdout.strip() == "3"


def sized_pdf(size: int) -> bytes:
    pad = size - len(make_pdf(page_extra="/Pad ()"))
    pdf = make_pdf(page_extra=f"/Pad ({'x' * (pad - 40)})")
    pdf = make_pdf(page_extra=f"/Pad ({'x' * (pad - 40 + size - len(pdf))})")
    assert len(pdf) == size
    return pdf


def test_30_mb_goes_through_and_more_gets_the_message_of_the_app(
    copy: Copy, browser: Browser, tmp_path: Path
) -> None:
    teacher = signed_in(browser, TEACHER)
    for size, answer in (
        (MB30, "Đang đọc đề"),
        (31 * 1024 * 1024, "Tệp lớn hơn 30 MB"),
        (45_000_000, "Tệp lớn hơn 30 MB"),
    ):
        path = tmp_path / f"{size}.pdf"
        path.write_bytes(sized_pdf(size))
        for _ in range(1 if size == MB30 else 5):  # an early refusal races the rest of the upload
            new_test(teacher, "Từ đề PDF", f"Đề {size}")
            teacher.get_by_label("PDF đề thi").set_input_files(path)
            teacher.get_by_role("button", name="Tải lên và xử lý").click()
            expect(teacher.get_by_text(answer)).to_be_visible(timeout=60_000)


def test_a_long_test_goes_through_and_too_long_a_body_gets_an_error_of_the_app(
    copy: Copy, browser: Browser
) -> None:
    teacher = signed_in(browser, TEACHER)
    tid = new_test(teacher, "Tự soạn", "Đề dài")
    # `invalid_input`: the API read the whole body and checked it.
    for size, answer in ((5_000_000, [400, "invalid_input"]), (6_000_000, [413, "too_large"]),
                         (40_000_000, [413, "file_too_large"])):  # fmt: skip
        got = teacher.evaluate(
            """async ([url, size]) => {
                const r = await fetch(url, {method: 'PUT', headers: {'content-type': 'application/json'},
                    body: JSON.stringify({sections: 'x'.repeat(size)})});
                return [r.status, (await r.json()).error]; }""",
            [f"/api/tests/{tid}/structure", size],
        )
        assert got == answer
    assert '"error":"file_too_large"' not in copy.logs("api")


def test_a_body_that_stops_or_trickles_is_dropped_and_a_slow_one_is_not(copy: Copy, browser: Browser) -> None:
    teacher = signed_in(browser, TEACHER)
    tid = new_test(teacher, "Tự soạn", "Đề mạng chậm")
    [cookie] = [c for c in teacher.context.cookies() if c["name"] == "npa_session"]
    took: dict[str, float] = {}

    def held(name: str, trickle: bool) -> None:
        port = int(copy.url.rsplit(":", 1)[1])
        c = http.client.HTTPSConnection("localhost", port, context=ssl._create_unverified_context())
        c.putrequest("POST", "/api/auth/login")
        c.putheader("content-length", "60000")
        started = time.monotonic()
        c.endheaders(b"x" * 50_000)
        while trickle and time.monotonic() - started < 28:
            c.send(b"x")
            time.sleep(1)
        assert c.getresponse().status >= 400
        took[name] = time.monotonic() - started

    threads = [threading.Thread(target=held, args=(f"{n}", n % 2 == 1)) for n in range(6)]
    for t in threads:
        t.start()
    slow = subprocess.run(  # 45 seconds, longer than the first 30, but always moving
        ["curl", "-sk", "-w", " %{http_code} %{time_total}", "--limit-rate", "70K", "-X", "PUT",
         "-H", "content-type: application/json", "-b", f"npa_session={cookie['value']}",
         "--data-binary", "@-", f"{copy.url}/api/tests/{tid}/structure"],
        input=json.dumps({"sections": "x" * 3_200_000}), capture_output=True, text=True,
    ).stdout.split()  # fmt: skip
    for t in threads:
        t.join()
    assert slow[:2] == ['{"error":"invalid_input"}', "400"] and float(slow[2]) > 35
    assert len(took) == 6 and all(28 < seconds < 45 for seconds in took.values())


CALL = """
import http.client, json, socket, ssl
def call(forged):
    c = http.client.HTTPSConnection("localhost", context=ssl._create_unverified_context())
    c._create_connection = lambda address, *rest: socket.create_connection(("web", 443))
    c.request("POST", "/api/auth/login", json.dumps({"email": "nobody@test.local", "password": "wrong"}),
              {"content-type": "application/json", "x-forwarded-for": forged, "x-real-ip": forged,
               "forwarded": f"for={forged}"})
    return c.getresponse().status
"""


def test_the_request_limit_counts_the_real_address(copy: Copy) -> None:
    """Two containers are two addresses. The first one claims another address in every request."""
    first = json.loads(copy.python(CALL + "print([call(f'203.0.113.{n}') for n in range(12)])"))
    assert first == [401] * 10 + [429] * 2
    second = copy.python(CALL + "print(call('203.0.113.1'))", "run", "--rm", "--no-deps", "-T", "migrate")
    assert second == "401"


def test_an_answer_that_takes_more_than_60_seconds_arrives(copy: Copy, browser: Browser) -> None:
    lock = "begin; lock table users in access exclusive mode; select pg_sleep(65); commit"
    holder = threading.Thread(target=copy.sql, args=(lock,))
    holder.start()
    time.sleep(2)
    body = json.dumps({"email": "nobody@test.local", "password": "wrong"})
    got = subprocess.run(
        ["curl", "-sk", "-w", " %{http_code} %{time_total}", "-H", "content-type: application/json",
         "-d", body, f"{copy.url}/api/auth/login"], capture_output=True, text=True,
    ).stdout.split()  # fmt: skip
    holder.join()
    assert (got[0], got[1]) == ('{"error":"invalid_credentials"}', "401")
    assert float(got[2]) > 60


def test_no_code_link_or_row_reaches_a_log_even_with_the_api_off(copy: Copy, browser: Browser) -> None:
    page = signed_in(browser, STUDENT, STUDENT_PASSWORD)
    token = "TOKEN" + secrets.token_hex(8)
    copy.run("stop", "api")
    try:
        page.goto(f"{copy.url}/join/{copy.code}")
        assert fetch_status(page, f"/api/invites/{copy.code}") == 502
        page.goto(f"{copy.url}/reset-password?token={token}")
        assert fetch_status(page, f"/api/unknown?token={token}") == 502
        assert fetch_status(page, "/npa-files/tests/x.pdf?X-Amz-Signature=abc") == 403
        copy.run("stop", "minio")
        assert fetch_status(page, "/npa-files/tests/x.pdf?X-Amz-Signature=abc") == 502
    finally:
        copy.up()
    page.goto(f"{copy.url}/reset-password?token={token}")
    assert fetch_status(page, f"/api/invites/{copy.code}") == 200
    refused = copy.sql("insert into users (email, role) values ('row-marker@test.local', 'nobody')", ok=False)
    assert refused.returncode != 0 and "row-marker" in refused.stderr

    logs = copy.logs()
    assert '"status":502' in copy.logs("web")  # the refusals were logged, so there was something to hide
    assert "ERROR:" in copy.logs("db")
    for word in (copy.code, token, "X-Amz-", "row-marker", STUDENT, *copy.secrets.values()):
        assert word not in logs, "a private value is in a log"


def test_health_says_so_when_the_database_is_off_and_the_api_recovers_alone(copy: Copy) -> None:
    copy.run("stop", "db")
    code, took = copy.health()
    assert code == 503 and took < 5
    copy.run("start", "db")
    copy.wait_healthy()


def test_every_service_comes_back_after_it_dies(copy: Copy) -> None:
    for service in ("db", "minio", "api", "web"):  # all at once, in no useful order, as after a reboot
        copy.run("exec", "-T", service, "sh", "-c", "kill -TERM 1 || kill -INT 1")
    time.sleep(3)
    copy.wait_healthy()
    assert [copy.state(s) for s in ("db", "minio", "api", "web")] == ["running"] * 4


def test_a_failed_migration_stops_the_start_and_data_survives(
    copy: Copy, browser: Browser, tmp_path: Path
) -> None:
    copy.run("down")
    (tmp_path / "bad.sql").write_text("select no_such_column;")
    target = "/app/backend/npa_api/migrations/9999_bad.sql"
    (tmp_path / "bad.yml").write_text(
        json.dumps({"services": {"migrate": {"volumes": [f"{tmp_path / 'bad.sql'}:{target}:ro"]}}})
    )
    bad = copy.run("-f", str(tmp_path / "bad.yml"), "up", "-d", "--wait", ok=False)
    assert bad.returncode != 0
    assert "Migration 9999_bad.sql failed" in copy.logs("migrate")
    assert not {copy.state("api"), copy.state("web")} & {"running", "restarting"}

    copy.up()  # new containers over the old volumes, as after an update
    student = signed_in(browser, STUDENT, STUDENT_PASSWORD)
    student.goto(f"{copy.url}/assignments")
    enter_room(student)
    student.wait_for_function(f"({DARK_PIXELS})() > 100", timeout=15_000)


def test_down_leaves_only_the_four_named_volumes(copy: Copy) -> None:
    containers = copy.run("ps", "-aq").stdout.split()
    names = "{{range .Mounts}}{{if .Name}}{{.Name}} {{end}}{{end}}"
    mounts = subprocess.run(
        ["docker", "inspect", "--format", names, *containers], capture_output=True, text=True,
    ).stdout.split()  # fmt: skip
    assert len(containers) == 7
    assert set(mounts) == {f"{PROJECT}_{v}" for v in ("db-data", "minio-data", "caddy-data", "caddy-config")}


# Answers at the address of the real one, so the worker runs as it is. It says what it got, never the key.
GEMINI = """
import json, ssl, time
from http.server import BaseHTTPRequestHandler, HTTPServer
class Gemini(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["content-length"])).decode()
        print("asked", self.path, bool(self.headers["x-goog-api-key"]), "%PDF" in body, flush=True)
        time.sleep(6 if "Slow zorbs" in body else 0)
        question = {"number": 1, "questionType": "short_answer", "options": []}
        question["prompt"] = "Where do zorbs live?"
        section = {"title": "Zorbs", "passagePages": [1], "questionPages": [2], "questions": [question]}
        text = json.dumps({"sections": [section]})
        reply = json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode()
        self.send_response(200)
        self.send_header("content-length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)
server = HTTPServer(("", 443), Gemini)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain("/fake/cert.pem", "/fake/key.pem")
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
"""


def fake_gemini(folder: Path) -> Path:
    name = "generativelanguage.googleapis.com"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={name}",
         "-addext", f"subjectAltName=DNS:{name}", "-keyout", folder / "key.pem", "-out", folder / "cert.pem"],
        capture_output=True, check=True,
    )  # fmt: skip
    (folder / "key.pem").chmod(0o644)
    (folder / "gemini.py").write_text(GEMINI)
    mounted = {"volumes": [f"{folder}:/fake:ro"]}
    gemini = {"image": f"{PROJECT}-api", "command": ["python", "/fake/gemini.py"],
              "networks": {"default": {"aliases": [name]}}}  # fmt: skip
    worker = {"environment": {"SSL_CERT_FILE": "/fake/cert.pem"}}
    (folder / "fake.yml").write_text(json.dumps(
        {"services": {"gemini": gemini | mounted, "worker": worker | mounted}}))  # fmt: skip
    return folder / "fake.yml"


def test_the_worker_reads_what_waited_once_it_has_a_key(
    copy: Copy, browser: Browser, tmp_path_factory: pytest.TempPathFactory
) -> None:
    teacher = signed_in(browser, TEACHER)

    def upload(title: str, text: str | None) -> str:
        tid = new_test(teacher, "Từ đề PDF", title)
        teacher.get_by_label("PDF đề thi").set_input_files(
            {"name": "exam.pdf", "mimeType": "application/pdf", "buffer": make_pdf(2, text)}
        )
        teacher.get_by_role("button", name="Tải lên và xử lý").click()
        expect(teacher.locator(".processing")).to_be_visible()
        return str(tid)

    def job(tid: str) -> str:
        return copy.sql(
            "select state, attempts from ocr_jobs j join test_assets a on a.id = j.asset_id"
            f" where a.test_id = '{tid}'"
        ).stdout.strip()

    def wait_for(tid: str, state: str) -> None:
        deadline = time.monotonic() + 60
        while job(tid) != state:
            assert time.monotonic() < deadline, f"{job(tid)}, not {state}: {copy.logs('worker', 'gemini')}"
            time.sleep(0.3)

    scan, typed = upload("Đề scan", None), upload("Đề có chữ", "Zorbs live in caves")
    assert copy.state("worker") == "absent" and job(typed) == job(scan) == "queued|0"
    # The key arrives. Nothing is uploaded again.
    fake = str(fake_gemini(tmp_path_factory.mktemp("gemini")))
    keys = {
        "GEMINI_API_KEY": "zorb-gemini-key",
        "READER_DB_PASSWORD": secrets.token_hex(24),
        "COMPOSE_PROFILES": "worker",
    }
    copy.run("-f", fake, "up", "-d", "--wait", env=keys)
    expect(teacher.get_by_text("Where do zorbs live?").first).to_be_visible(timeout=60_000)
    assert (job(typed), job(scan)) == ("done|1", "queued|0")
    teacher.goto(f"{copy.url}/tests/{scan}/structure")
    expect(teacher.get_by_text("PDF này là bản scan nên trang chưa đọc được")).to_be_visible()

    inspect = ["docker", "inspect", f"{PROJECT}-worker-1"]
    host = json.loads(subprocess.check_output(inspect))[0]["HostConfig"]
    assert (host["NanoCpus"], host["Memory"], host["PortBindings"]) == (500_000_000, 512 * 1024**2, {})

    # A stop lets the file finish. One that is killed anyway leaves its file to the next worker.
    slow = upload("Đề đọc lâu", "Slow zorbs live in caves")
    wait_for(slow, "running|1")
    copy.run("-f", fake, "stop", "worker", env=keys)
    assert job(slow) == "done|1"
    copy.run("-f", fake, "start", "worker", env=keys)
    killed = upload("Đề bị cắt ngang", "Slow zorbs live in caves")
    wait_for(killed, "running|1")
    copy.run("-f", fake, "kill", "worker", env=keys)
    copy.sql("update ocr_jobs set lease_until = now() - interval '1 second' where state = 'running'")
    copy.run("-f", fake, "up", "-d", "--wait", env=keys)
    wait_for(killed, "done|2")

    def asked() -> int:
        return copy.run("-f", fake, "logs", "gemini", env=keys).stdout.count("asked /")

    before = asked()
    done = subprocess.run([str(DEPLOY / "smoke.sh")], env=copy.env | keys, capture_output=True, text=True)
    assert done.returncode == 0 and "CHÚ Ý" not in done.stdout, done.stdout + done.stderr
    assert asked() == before + 1

    logs = copy.run("-f", fake, "logs", "--no-color", env=keys).stdout
    assert "asked /v1beta/models/gemini-3.5-flash-lite:generateContent True False" in logs
    assert " True True" not in logs, "a PDF was sent"
    assert not any(value in logs for value in keys.values())
    # Without the key the worker goes away, and the site stays.
    copy.run("stop", "worker")
    copy.run("rm", "-f", "worker")
    copy.run("up", "-d", "--wait", "--remove-orphans")
    assert copy.state("worker") == "absent" and copy.health()[0] == 200


def test_the_images_hold_only_the_app(copy: Copy) -> None:
    # Only what the build copied: node_modules and .venv of this machine never match the allowlist.
    looked_for = "-name '.env*' -o -name exam -o -name ocr -o -name node_modules -o -name .git -o -name tests"
    for service, folder in (("api", "/app"), ("web", "/srv")):
        find = f"find {folder} -path '*/.venv' -prune -o \\( {looked_for} \\) -print; ls -A {folder}"
        out = copy.run("exec", "-T", service, "sh", "-c", find).stdout.split()
        assert out == (["backend"] if service == "api" else ["assets", "index.html", "pdfjs-wasm"])
        image = f"{PROJECT}-{service}"
        about = subprocess.run(["docker", "image", "inspect", image], capture_output=True, text=True).stdout
        assert not any(secret in about for secret in copy.secrets.values())
    assert copy.run("exec", "-T", "api", "id", "-un").stdout.strip() == "app"


def test_the_smoke_test_passes_on_a_copy_with_data(copy: Copy) -> None:
    done = subprocess.run([str(DEPLOY / "smoke.sh")], env=copy.env, capture_output=True, text=True)
    print(done.stdout)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "KHÔNG ĐẠT" not in done.stdout and "BỎ QUA" not in done.stdout
    http = subprocess.run(
        ["curl", "-s", "-o", "/dev/null", "-w", "%{redirect_url}", f"{copy.http}/login"],
        capture_output=True, text=True,
    )  # fmt: skip
    assert http.stdout == f"{copy.url}/login"
