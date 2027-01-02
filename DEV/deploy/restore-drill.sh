#!/usr/bin/env bash
# Proves that a backup can be restored: builds a second copy from it, checks that, then removes it.
#   ./restore-drill.sh [--keep] [folder of one backup]    without a folder: the newest one on this machine
#   ./restore-drill.sh --clean                            removes a copy that --keep left
set -euo pipefail
umask 077
keep='' backup=''
case ${1:-} in --keep) keep=1; shift ;; esac
case ${1:-} in
  --clean) clean_only=1 ;;
  -*) echo "Cách dùng: deploy/restore-drill.sh [--keep] [thư mục của một bản sao lưu] | --clean" >&2; exit 2 ;;
  ?*) backup=$(cd "$1" 2>/dev/null && pwd -P) || { echo "KHÔNG ĐẠT: không có thư mục $1" >&2; exit 1; } ;;
esac
cd "$(dirname "$0")"
. ./backup-lib.sh

# Its own name, ports and passwords, and no setting of this machine. Only this machine can open it.
export COMPOSE_PROJECT_NAME=panxg-drill COMPOSE_ENV_FILES=/dev/null BIND_ADDRESS=127.0.0.1
export SITE_ADDRESS=localhost PUBLIC_URL=https://localhost:18443 HTTPS_PORT=18443 HTTP_PORT=18080
export DB_LOCAL_PORT=25432 S3_LOCAL_PORT=29000
unset GOOGLE_CLIENT_ID GEMINI_API_KEY READER_DB_PASSWORD COMPOSE_PROFILES GROQ_API_KEY AI_EXPLANATIONS AI_CHAT AI_REVIEW_CHAT AI_CLASS_CHAT CLASS_AI_CHAT_ENABLED SMTP_HOST SMTP_PORT SMTP_USER SMTP_PASSWORD
for name in POSTGRES_PASSWORD APP_DB_PASSWORD S3_ACCESS_KEY S3_SECRET_KEY; do export "$name=$(openssl rand -hex 24)"; done

# The only command here that deletes. The name is written out: it can never be the running copy.
clean() { docker compose -p panxg-drill -f compose.yml down -v --rmi local --remove-orphans; }
left() { docker ps -aq --filter label=com.docker.compose.project=panxg-drill; docker volume ls -q --filter label=com.docker.compose.project=panxg-drill; }
remove() { # more than once: Docker may still finish what a stopped command asked for
  for _ in 1 2 3; do
    clean && sleep 1 && [ -z "$(left)" ] && return
  done
  return 1
}
if [ -n "${clean_only:-}" ]; then remove; echo "Đã xóa bản diễn tập."; exit; fi
# On a server: no update changes the code under this, and no second drill removes this copy. A Mac has no flock.
if type flock >/dev/null 2>&1; then lock; fi

verdict="KHÔNG ĐẠT: bị dừng giữa chừng."
passed=
finish() {
  if [ -z "$passed" ] || [ -z "$keep" ]; then
    remove || echo "CHÚ Ý: chưa xóa được bản diễn tập, trong đó có dữ liệu học viên. Chạy: deploy/restore-drill.sh --clean" >&2
  fi
  echo "$verdict"
  [ -n "$passed" ] || exit 1
}
trap finish EXIT
trap 'exit 130' INT TERM HUP
fail() { verdict="KHÔNG ĐẠT: $*"; exit 1; }

if [ -z "$backup" ]; then
  for all in /var/backups/panxg "$HOME/PANXG-backup"; do
    newest=$(copies "$all" | tail -1)
    [ -z "$newest" ] || { backup=$all/$newest; break; }
  done
  [ -n "$backup" ] || fail "máy này chưa có bản sao lưu nào."
fi
echo "Diễn tập với $backup"
remove || fail "không xóa được bản diễn tập cũ. Docker có đang chạy không?"
./restore.sh --project panxg-drill "$backup" || fail "không khôi phục được. Lý do ở dòng DỪNG phía trên."

# What the restored database says about its files, against what the restored file store gives back.
assets=$(sql -c "select sha256, byte_size, storage_key from test_assets") || fail "không đọc được danh sách file đề."
files=$(compose exec -T api python -c '
import hashlib, sys, tempfile
from pathlib import Path
from npa_api.shared.infrastructure.storage import create_store
store, good = create_store(), 0
for line in sys.stdin.read().split():
    sha256, size, key = line.split("|")
    with tempfile.NamedTemporaryFile() as file:
        try:
            store.get(key, Path(file.name))
        except Exception as err:
            print(f"{key}: không tải được ({type(err).__name__})")
            continue
        data = Path(file.name).read_bytes()
    if len(data) != int(size):
        print(f"{key}: sai kích thước")
    elif hashlib.sha256(data).hexdigest() != sha256:
        print(f"{key}: sai mã băm")
    else:
        good += 1
print(f"{good} file đúng")' <<<"$assets") || fail "không kiểm được file đề."
echo "$files"
want=$(manifest "$backup" counts | sed -n 's/.*"test_assets" : \([0-9]*\).*/\1/p')
[ "$files" = "$want file đúng" ] || fail "có file đề thiếu hoặc sai, xem ở trên. Cần đủ $want file."

checks=$(./smoke.sh "$PUBLIC_URL") || { echo "$checks"; fail "bản dựng lại có mục KHÔNG ĐẠT ở trên."; }
echo "$checks"
# smoke.sh skips this check when it finds no API container.
grep -q '^ĐẠT .*không đọc được dòng nào khi chưa có danh tính' <<<"$checks" || fail "chưa kiểm được quyền của npa_app."

passed=1
verdict="ĐẠT: khôi phục được bản sao lưu lúc $(manifest "$backup" created_at) (giờ UTC), mã $(manifest "$backup" commit)"
[ -z "$keep" ] || verdict="$verdict
Mở $PUBLIC_URL trên máy này, bỏ qua cảnh báo chứng chỉ, đăng nhập bằng tài khoản như trên trang thật.
Bản này có dữ liệu học viên. Xem xong thì xóa: deploy/restore-drill.sh --clean"
