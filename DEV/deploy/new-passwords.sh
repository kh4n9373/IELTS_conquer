#!/usr/bin/env bash
# On the server, when the Mac of the worker was lost or a password of deploy/.env got out: new passwords for the
# database and the file store, everyone signed out, the key of the worker gone. Guide: section 14 of HUONG_DAN.md
# It needs none of the old passwords, so after a stop at any point the same command puts things right.
set -euo pipefail
cd "$(dirname "$0")"
. ./backup-lib.sh
[ $# = 0 ] || { echo "Cách dùng: deploy/new-passwords.sh" >&2; exit 2; }
[ "$(id -u)" = 0 ] || die "cần quyền root. Gõ: sudo -i, vào lại thư mục này rồi chạy lại."
[ -f .env ] || die "máy này chưa cài trang, hoặc mất file deploy/.env."
lock
unset POSTGRES_PASSWORD APP_DB_PASSWORD S3_ACCESS_KEY S3_SECRET_KEY READER_DB_PASSWORD # of this terminal: they would win over .env

echo "Lệnh này gỡ khóa của worker, sao lưu, rồi đổi mật khẩu của database và kho file.
Mọi người, kể cả bạn, phải đăng nhập lại. Trang ngắt khoảng một phút. Bài làm đã lưu và file đề không mất."
open=$(open_attempts 2>/dev/null) || open="không đếm được"
[ "$open" = 0 ] || echo "Số Lượt làm chưa nộp: $open. Học viên đăng nhập lại rồi làm tiếp được."
read -rp "Gõ \"doi\" để làm, Enter để dừng: " answer || true
[ "$answer" = doi ] || die "chưa làm gì."

# After a stop halfway these two may be off, or have passwords from before it. Otherwise this changes nothing.
clear_leftovers || true
limited 300 docker compose -f compose.yml up -d --wait db minio </dev/null ||
  echo "CHÚ Ý: database hoặc kho file không chạy, hoặc không trả lời sau 5 phút. Lệnh này dừng thì chạy lại: deploy/new-passwords.sh" >&2
./add-tunnel-user.sh --remove
./backup.sh || die "chưa sao lưu được nên chưa đổi mật khẩu nào. Khóa của worker đã bị gỡ. Sửa lỗi ở trên rồi chạy lại lệnh này."
old=$(for name in POSTGRES_PASSWORD APP_DB_PASSWORD S3_ACCESS_KEY S3_SECRET_KEY; do setting $name; done)

swap() {
  local again="Chạy lại: deploy/new-passwords.sh"
  rm -f .good # auto-update.sh leaves a site without it alone
  compose stop web api worker --timeout 10 || die "không dừng được trang. $again"
  for name in POSTGRES_PASSWORD APP_DB_PASSWORD S3_ACCESS_KEY S3_SECRET_KEY; do
    save $name "$(openssl rand -hex 24)" || die "không ghi được deploy/.env, trang đang tắt. Ổ đĩa đầy thì dọn bớt. $again"
  done
  # Of the worker on this server. The start below gives it to the database.
  [ -z "$(setting READER_DB_PASSWORD)" ] || save READER_DB_PASSWORD "$(openssl rand -hex 24)" ||
    die "không ghi được deploy/.env, trang đang tắt. $again"
  # Through the socket inside the container, which asks for no password.
  sql >/dev/null <<SQL || die "chưa đổi được mật khẩu database, trang đang tắt. $again"
alter role npa_owner password '$(setting POSTGRES_PASSWORD)';
alter role npa_app password '$(setting APP_DB_PASSWORD)';
select pg_terminate_backend(pid) from pg_stat_activity where usename in ('npa_app', 'npa_reader');
SQL
  # Now that nobody can make another one.
  end_sessions || die "chưa hủy được các phiên đăng nhập, trang đang tắt. $again"
  start || die "đã đổi mật khẩu nhưng trang chưa chạy được. $again
Vẫn vậy thì: deploy/setup.sh"
  # From the container of the API, because PostgreSQL asks nobody for a password inside its own.
  compose exec -T api python -c '
import os, sys, tempfile
from pathlib import Path
import psycopg
from botocore.exceptions import ClientError
from npa_api.shared.infrastructure.storage import create_store
owner, app, key, secret = sys.stdin.read().split()
for user, password in (("npa_owner", owner), ("npa_app", app)):
    try:
        psycopg.connect(host="db", dbname="npa", user=user, password=password, connect_timeout=20).close()
        sys.exit(f"{user}: mật khẩu cũ vẫn vào được")
    except psycopg.OperationalError as err:
        if "password authentication failed" not in str(err):
            sys.exit(f"{user}: không kiểm được")
os.environ |= {"S3_ACCESS_KEY": key, "S3_SECRET_KEY": secret}
try:
    create_store().get("no-such-file", Path(tempfile.mkdtemp()) / "x")
except ClientError as err:
    if err.response["Error"]["Code"] == "403":
        sys.exit()
sys.exit("kho file: khóa cũ vẫn dùng được, hoặc không kiểm được")' <<<"$old" ||
    die "chưa chắc mật khẩu cũ đã hết dùng được. $again"
  echo "ĐẠT        Mật khẩu cũ của database và kho file không còn dùng được"
  ./smoke.sh || die "trang có mục KHÔNG ĐẠT ở trên. $again"
  passed
  echo "XONG: đã đổi mật khẩu, mọi người phải đăng nhập lại. Có dùng worker ở máy Mac thì cài lại: mục 13 của HUONG_DAN.md."
}
away swap
