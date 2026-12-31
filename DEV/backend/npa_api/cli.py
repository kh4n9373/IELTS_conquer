import os
import smtplib
import ssl
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from .identity.application.ports import Accounts, Mail
from .identity.application.sign_in import RESET_TTL, SendPasswordLink
from .identity.domain.passwords import hash_password
from .identity.infrastructure.accounts import PostgresAccounts
from .identity.infrastructure.mail import smtp_from_env
from .shared.domain.text import normalize_email
from .shared.infrastructure.db import Conn, migrate
from .shared.infrastructure.logs import type_name
from .tutoring.domain.ai_gate import gate_data, render
from .tutoring.domain.explanations import most_requests, not_rewritable, outdated
from .tutoring.infrastructure.ai_gate import read_test
from .tutoring.infrastructure.explanation_jobs import queue_explanations
from .tutoring.infrastructure.explanations import (
    delete_ai_explanations,
    lock_test,
    read_items,
    read_stored,
)

# Exam text and answers: git ignores DEV/exam/.
AI_GATE_DIR = Path(__file__).parents[2] / "exam" / "ai-gate"


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        sys.exit(f"{name} is required")
    return value


def migrate_command() -> None:
    url = _required("DATABASE_OWNER_URL")
    migrate(url)
    print("Migrations applied")
    for role, name in (("npa_app", "APP_DB_PASSWORD"), ("npa_reader", "READER_DB_PASSWORD")):
        if password := os.environ.get(name):
            with psycopg.connect(url) as conn:
                conn.execute(
                    sql.SQL("alter role {} password {}").format(sql.Identifier(role), sql.Literal(password))
                )
            print(f"Password of {role} set")


def create_admin_command() -> None:
    # The password comes from the environment so it never lands in shell history.
    password = _required("ADMIN_PASSWORD")
    if not 12 <= len(password) <= 200:
        sys.exit("Chưa tạo admin: mật khẩu phải có từ 12 đến 200 ký tự.")
    try:
        email = normalize_email(_required("ADMIN_EMAIL"))
    except ValueError:
        sys.exit("Chưa tạo admin: email không đúng dạng.")
    with _transaction("DATABASE_OWNER_URL") as conn:
        try:
            conn.execute(
                "insert into users (email, password_hash, display_name, role)"
                " values (%s, %s, 'Admin', 'admin')",
                (email, hash_password(password)),
            )
        except psycopg.errors.UniqueViolation as err:
            sys.exit(f"Chưa tạo admin: email này đã có tài khoản, giữ nguyên như cũ. ({type_name(err)})")
    print(f"Đã tạo admin: {email}")


@dataclass(frozen=True)
class _KeptMail:
    """Holds the mail for the command to print, instead of sending it."""

    mails: list[Mail] = field(default_factory=list)

    def send(self, mail: Mail) -> None:
        self.mails.append(mail)


def password_link_command() -> None:
    """Prints a link that sets a password, as "forgot password" would mail it."""
    if len(sys.argv) != 2:
        sys.exit("Cách dùng: npa-password-link <email>")
    if os.getpid() == 1:  # Docker logs what the first process of a container prints, not what `exec` prints
        sys.exit("Chưa tạo link, vì link sẽ nằm lại trong log. Dùng docker compose exec, không dùng run.")
    try:
        email = normalize_email(sys.argv[1])
    except ValueError:
        sys.exit("Email không đúng dạng.")
    public_url = _required("PUBLIC_URL")

    @contextmanager
    def begin() -> Iterator[Accounts]:
        with _transaction("DATABASE_URL") as conn:
            yield PostgresAccounts(conn)

    kept = _KeptMail()
    if not SendPasswordLink(begin, lambda: datetime.now(UTC), kept, public_url)(email, RESET_TTL, ""):
        with begin() as accounts:
            account = accounts.find(email)
        if account is None:
            sys.exit("Chưa tạo link: không có tài khoản nào dùng email này.")
        if account.status == "pending":
            sys.exit("Chưa tạo link: tài khoản này còn chờ duyệt. Duyệt ở trang quản trị trước.")
        sys.exit("Chưa tạo link: tài khoản này đang bị khóa. Lệnh này không mở khóa.")
    print("Link dùng một lần, hết hạn sau 1 giờ. Link cũ của tài khoản này không dùng được nữa.")
    print("Ai có link cũng đặt được mật khẩu: chỉ gửi riêng cho đúng chủ tài khoản.")
    print(kept.mails[0].text.splitlines()[-1])


def test_mail_command() -> None:
    """Sends one mail with the settings of the server, and says in plain words what is wrong with them."""
    if len(sys.argv) != 2:
        sys.exit("Cách dùng: npa-test-mail <email nhận thử>")
    try:
        to = normalize_email(sys.argv[1])
    except ValueError:
        sys.exit("Email không đúng dạng.")
    try:
        mailer = smtp_from_env()
    except RuntimeError as err:  # names the settings, never their values
        sys.exit(f"Cài đặt gửi email chưa đúng: {err}")
    if mailer is None:
        sys.exit("Chưa cài đặt gửi email. Chạy deploy/setup.sh và nhập địa chỉ Gmail.")
    text = "Máy chủ PANXG English gửi được email. Bạn không cần làm gì thêm."
    try:
        mailer.send(Mail(to, "PANXG English: thư thử", text))
    except Exception as err:  # its text may hold the addresses
        if isinstance(err, smtplib.SMTPAuthenticationError) and err.smtp_code < 500:
            why = (
                "máy chủ mail tạm từ chối đăng nhập, thường vì đăng nhập quá nhiều lần."
                " Chờ một giờ rồi thử lại, chưa cần tạo mật khẩu ứng dụng mới."
            )
        elif isinstance(err, smtplib.SMTPAuthenticationError):
            why = "máy chủ mail không nhận địa chỉ hoặc mật khẩu ứng dụng. Tạo mật khẩu ứng dụng mới."
        elif isinstance(err, ssl.SSLError):
            why = "chứng chỉ hoặc kết nối mã hóa của máy chủ mail không tin được."
        elif isinstance(err, smtplib.SMTPServerDisconnected | TimeoutError):
            why = "máy chủ mail không trả lời, hoặc ngắt giữa chừng."
        elif isinstance(err, smtplib.SMTPException):
            why = "máy chủ mail từ chối. Có thể sai địa chỉ nhận, hoặc đã hết số email của hôm nay."
        else:
            why = "Không nối được tới máy chủ mail. Nhà cung cấp máy chủ có thể đang chặn cổng gửi mail."
        sys.exit(f"Chưa gửi được: {why} ({type_name(err)})")
    print("Đã gửi. Mở hộp thư đó xem, kể cả mục Thư rác (Spam).")


def _test_id(text: str) -> UUID:
    try:
        return UUID(text)
    except ValueError:
        sys.exit("Mã Đề không đúng. Mã là phần sau /tests/ trên thanh địa chỉ khi mở Đề.")


@contextmanager
def _transaction(url_name: str) -> Iterator[Conn]:
    """Ends the command with a message when the database is away, not migrated or refuses."""
    url = _required(url_name)
    try:
        conn = psycopg.connect(url, row_factory=dict_row, connect_timeout=10)
    except psycopg.Error:  # its text may hold the address and the password
        sys.exit(f"Không kết nối được cơ sở dữ liệu. Kiểm tra Docker đang chạy và {url_name}.")
    try:
        with conn:
            yield conn
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
        sys.exit("Cơ sở dữ liệu chưa được cập nhật. Chạy npa-migrate rồi chạy lại lệnh này.")
    except (psycopg.IntegrityError, psycopg.DataError) as err:  # their text holds the row or a value of it
        sys.exit(f"Cơ sở dữ liệu từ chối: {type_name(err)}")


def ai_gate_command() -> None:
    """Writes the page on which the PO grades the explanations of one test. Only reads, and calls no AI."""
    if len(sys.argv) != 2:
        sys.exit("Cách dùng: npa-ai-gate <mã Đề>")
    test_id = _test_id(sys.argv[1])
    with _transaction("DATABASE_OWNER_URL") as conn:
        conn.read_only = True
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        test = read_test(conn, test_id)
    if test is None:
        sys.exit("Không có Đề nào mang mã này.")
    if not test.approved:
        sys.exit("Đề này chưa có Phiên bản đã duyệt của bảng đáp án. Duyệt đáp án và xuất bản Đề trước.")
    if not test.questions:
        sys.exit("Đề này không có câu nào.")
    data = gate_data(test_id, test)
    path = AI_GATE_DIR / f"{test_id}.html"
    try:
        AI_GATE_DIR.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)
        path.chmod(0o600)  # also when the file was there before
        path.write_text(render(data), encoding="utf-8")
    except OSError:
        sys.exit(f"Không ghi được file {path}. Kiểm tra quyền ghi của thư mục và dung lượng ổ đĩa.")
    questions = data["questions"]
    explained = sum(q["explanation"] is not None for q in questions)
    false = sum(any(not quote["real"] for quote in q["quotes"]) for q in questions)
    print(f"Đã tạo {path}")
    print(
        f"{len(questions)} câu, {explained} có Lời giải thích, {len(questions) - explained} chưa có,"
        f" {false} câu có trích dẫn không tìm thấy trong đề"
    )


def ai_rewrite_command() -> None:
    """Deletes chosen AI explanations and queues the job that writes them again. Calls no AI itself."""
    args = [a for a in sys.argv[1:] if a != "--yes"]
    if len(args) < 2:
        sys.exit("Cách dùng: npa-ai-rewrite <mã Đề> <số câu> [<số câu> ...] [--yes]")
    test_id = _test_id(args[0])
    if not all(a.isascii() and a.isdigit() for a in args[1:]):
        sys.exit("Số câu phải là các số cách nhau bằng dấu cách, ví dụ: 12 30")
    if os.environ.get("AI_EXPLANATIONS") != "1":
        sys.exit("Chưa đổi gì: Lời giải thích AI đang tắt, không ai viết lại. Đặt AI_EXPLANATIONS=1 trước.")
    numbers = sorted({int(a) for a in args[1:]})
    with _transaction("DATABASE_OWNER_URL") as conn:
        test = lock_test(conn, test_id)
        if test is None:
            sys.exit("Không có Đề nào mang mã này.")
        if test["status"] == "draft":
            sys.exit("Đề này chưa xuất bản nên không có gì để viết lại.")
        questions, items = test["questions"], read_items(conn, test_id)
        stored = read_stored(conn, list(questions.values()))
        refused = not_rewritable(numbers, questions, items, stored)
        if refused:
            reasons = [f"Câu {n}: {reason}" for n, reason in refused.items()]
            sys.exit("\n".join(["Chưa đổi gì, vì có câu không viết lại được:", *reasons]))
        chosen = [questions[n] for n in numbers]
        todo = outdated(items, {k: v for k, v in stored.items() if k not in chosen})
        print(f"Đề: {test['title']}")
        print(f"Viết lại Lời giải thích của {len(numbers)} câu: {', '.join(map(str, numbers))}")
        if len(todo) > len(numbers):
            print(f"Worker viết luôn {len(todo) - len(numbers)} câu khác đang thiếu hoặc đã cũ")
        print(f"Worker sẽ gọi AI tối đa {most_requests(todo)} lần, tính cả các lần thử lại")
        if "--yes" not in sys.argv:
            print("Chưa đổi gì. Chạy lại lệnh này kèm --yes để xóa bản cũ và xếp hàng viết lại.")
            return
        delete_ai_explanations(conn, chosen)
        queue_explanations(conn, test["teacher_id"], test_id)
    print(
        "Đã xóa bản cũ và xếp hàng. Học viên không thấy Lời giải thích của các câu này tới khi AI viết xong."
    )
