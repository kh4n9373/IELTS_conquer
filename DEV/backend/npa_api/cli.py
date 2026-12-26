import os
import sys
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .identity.domain.passwords import hash_password
from .shared.domain.text import normalize_email
from .shared.infrastructure.db import migrate
from .tutoring.domain.ai_gate import gate_data, render
from .tutoring.infrastructure.ai_gate import read_test

# Exam text and answers: git ignores DEV/exam/.
AI_GATE_DIR = Path(__file__).parents[2] / "exam" / "ai-gate"


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        sys.exit(f"{name} is required")
    return value


def migrate_command() -> None:
    migrate(_required("DATABASE_OWNER_URL"))
    print("Migrations applied")


def create_admin_command() -> None:
    # The password comes from the environment so it never lands in shell history.
    url = _required("DATABASE_OWNER_URL")
    password = _required("ADMIN_PASSWORD")
    if not 12 <= len(password) <= 200:
        sys.exit("ADMIN_PASSWORD must be 12 to 200 characters")
    try:
        email = normalize_email(_required("ADMIN_EMAIL"))
    except ValueError:
        sys.exit("ADMIN_EMAIL is not a valid email")
    with psycopg.connect(url) as conn:
        conn.execute(
            "insert into users (email, password_hash, display_name, role) values (%s, %s, 'Admin', 'admin')",
            (email, hash_password(password)),
        )
    print(f"Admin created: {email}")


def ai_gate_command() -> None:
    """Writes the page on which the PO grades the explanations of one test. Only reads, and calls no AI."""
    if len(sys.argv) != 2:
        sys.exit("Cách dùng: npa-ai-gate <mã Đề>")
    try:
        test_id = UUID(sys.argv[1])
    except ValueError:
        sys.exit("Mã Đề không đúng. Mã là phần sau /tests/ trên thanh địa chỉ khi mở Đề.")
    url = _required("DATABASE_OWNER_URL")
    try:
        conn = psycopg.connect(url, row_factory=dict_row, connect_timeout=10)
    except psycopg.Error:  # its text may hold the address and the password
        sys.exit("Không kết nối được cơ sở dữ liệu. Kiểm tra Docker đang chạy và DATABASE_OWNER_URL.")
    with conn:
        conn.read_only = True
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        try:
            test = read_test(conn, test_id)
        except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
            sys.exit("Cơ sở dữ liệu chưa được cập nhật. Chạy npa-migrate rồi chạy lại lệnh này.")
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
