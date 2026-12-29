"""deploy/compose.yml for real: builds the images, runs a throwaway copy on its own ports, then removes it.

Every name, password and page is invented. The tests share one copy and run in this order."""

import http.client
import json
import os
import re
import secrets
import ssl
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
        self.code = self.class_id = ""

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


def test_a_whole_round_over_https(copy: Copy, browser: Browser) -> None:
    admin = signed_in(browser, ADMIN)
    [cookie] = [c for c in admin.context.cookies() if c["name"] == "npa_session"]
    assert cookie["secure"] and cookie["httpOnly"]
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
