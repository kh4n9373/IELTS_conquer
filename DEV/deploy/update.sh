#!/usr/bin/env bash
# Puts the newest main on this server. Builds first, then replaces the running copy: ./update.sh [--force]
# --force: also while students have an attempt open.
set -euo pipefail
cd "$(dirname "$0")"
compose() { docker compose -f compose.yml "$@"; }
die() { echo "DỪNG: $*" >&2; exit 1; }
# The old images stay on the server under another name, so going back needs no build and no Internet.
rename() { local s; for s in migrate api web; do docker tag "panxg-$s:$1" "panxg-$s:$2" || return 1; done; }
case ${1:-} in "" | --force) force=${1:-} ;; *) die "cách dùng: deploy/update.sh [--force]" ;; esac

check_attempts() {
  [ -z "$force" ] || return 0
  local open
  open=$(compose exec -T db psql -qtAU npa_owner -d npa \
    -c "select count(*) from attempts where status = 'in_progress'" </dev/null) ||
    die "Không đếm được Lượt làm đang mở. Trang đang hỏng sẵn thì chạy: deploy/update.sh --force"
  [ "$open" = 0 ] || die "đang có $open Lượt làm chưa nộp. Chưa cập nhật gì.
Chờ nộp xong rồi chạy lại. Vẫn muốn cập nhật ngay: deploy/update.sh --force"
}

[ -z "$(git status --porcelain --untracked-files=no)" ] || die "có file code bị sửa trên máy chủ (xem: git status). Chưa cập nhật gì."
old=$(git rev-parse HEAD)
git fetch -q origin main
new=$(git rev-parse origin/main)
if [ "$new" = "$old" ]; then
  echo "Đang là bản mới nhất. Trang không chạy thì chạy: deploy/setup.sh"
  exit
fi

runs=$(curl -fsS --max-time 20 "https://api.github.com/repos/kh4n9373/IELTS_conquer/actions/workflows/ci.yml/runs?head_sha=$new&event=push&per_page=1") ||
  die "không hỏi được GitHub bản mới có đạt kiểm tra không. Chưa cập nhật gì, chạy lại sau."
result=$(grep -Eo '"conclusion": *("[a-z_]+"|null)' <<<"$runs" | sed 's/.*: *//; s/"//g; q') || true
case $result in
  success) ;;
  "" | null) die "GitHub chưa kiểm tra xong bản mới. Chưa cập nhật gì, chạy lại sau 10 phút." ;;
  *) die "bản mới không đạt kiểm tra trên GitHub ($result). Chưa cập nhật gì, chờ bản sửa." ;;
esac
check_attempts

rename latest running || die "chưa có bản nào trên máy chủ này. Chạy trước: deploy/setup.sh"
# Until the swap, any way out (an error, Ctrl+C, a lost connection) puts back the old code and the old images.
trap 'git checkout -q --detach "$old"; rename running latest' EXIT
git checkout -q --detach "$new"
echo "Đang dựng bản mới. Trang vẫn chạy bản cũ..."
compose build || die "bản mới không dựng được. Bản đang chạy giữ nguyên."
check_attempts # someone may have started during the build

./backup.sh "$old" || die "chưa sao lưu được nên chưa cập nhật gì. Bản đang chạy giữ nguyên."

rename running previous
echo "$old" >.previous
trap - EXIT
back="Quay lại bản cũ: deploy/rollback.sh"
compose up -d --wait --wait-timeout 300 || die "bản mới không khỏe. $back"
./smoke.sh || die "bản mới có mục KHÔNG ĐẠT ở trên. $back"
docker image prune -f --filter label=com.docker.compose.project=panxg >/dev/null # images of older versions
echo "XONG. Nếu thấy bản mới có lỗi: deploy/rollback.sh"
