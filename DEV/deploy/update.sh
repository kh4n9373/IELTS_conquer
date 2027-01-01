#!/usr/bin/env bash
# Puts the newest main on this server. Builds first, then replaces the running copy: ./update.sh [--force]
# --force: also while students have an attempt open.
set -euo pipefail
cd "$(dirname "$0")"
. ./lib.sh
case ${1:-} in "" | --force) force=${1:-} ;; *) die "cách dùng: deploy/update.sh [--force]" ;; esac
lock

check_attempts() {
  [ -z "$force" ] || return 0
  local open
  open=$(open_attempts) ||
    later "Không đếm được Lượt làm đang mở: database không trả lời, nên cũng không sao lưu được. Chưa cập nhật gì.
Bật lại trang trước: deploy/setup.sh. Rồi chạy lại: deploy/update.sh"
  [ "$open" = 0 ] || later "đang có $open Lượt làm chưa nộp. Chưa cập nhật gì.
Chờ nộp xong rồi chạy lại. Trang đang hỏng, hoặc vẫn muốn cập nhật ngay: deploy/update.sh --force"
}

unscheduled="CHÚ Ý: chưa cài được lịch sao lưu hằng đêm. Chạy: deploy/setup.sh"
[ -z "$(git status --porcelain --untracked-files=no)" ] || later "có file code bị sửa trên máy chủ (xem: git status). Chưa cập nhật gì."
old=$(git rev-parse HEAD)
limited 120 git fetch -q origin main || later "không lấy được code từ GitHub. Chưa cập nhật gì, chạy lại sau."
new=$(git rev-parse origin/main)
if [ "$new" = "$old" ]; then
  schedule || echo "$unscheduled"
  echo "Đang là bản mới nhất. Trang không chạy thì chạy: deploy/setup.sh"
  exit
fi

runs=$(curl -fsS --max-time 20 "https://api.github.com/repos/kh4n9373/IELTS_conquer/actions/workflows/ci.yml/runs?head_sha=$new&event=push&per_page=1") ||
  later "không hỏi được GitHub bản mới có đạt kiểm tra không. Chưa cập nhật gì, chạy lại sau."
result=$(grep -Eo '"conclusion": *("[a-z_]+"|null)' <<<"$runs" | sed 's/.*: *//; s/"//g; q') || true
case $result in
  success) ;;
  "" | null) later "GitHub chưa kiểm tra xong bản mới. Chưa cập nhật gì, chạy lại sau 10 phút." ;;
  *) later "bản mới không đạt kiểm tra trên GitHub ($result). Chưa cập nhật gì, chờ bản sửa." ;;
esac
check_attempts

rename latest running || die "chưa có bản nào trên máy chủ này. Chạy trước: deploy/setup.sh"
# Until the swap, any way out (an error, Ctrl+C, a lost connection) puts back the old code and the old images.
trap 'git checkout -q --detach "$old"; rename running latest' EXIT
git checkout -q --detach "$new"
echo "Đang dựng bản mới. Trang vẫn chạy bản cũ..."
compose build || die "bản mới không dựng được. Bản đang chạy giữ nguyên."
check_attempts # someone may have started during the build

./backup.sh "$old" || die "chưa sao lưu được nên chưa cập nhật gì. Bản đang chạy giữ nguyên.
Database hoặc kho file không trả lời thì bật lại trang trước: deploy/setup.sh. Rồi chạy lại: deploy/update.sh
Kho file bị treo thì gõ trước: docker compose -f deploy/compose.yml restart minio"
check_attempts # or during the backup

swap() {
  # Only a version that passed its checks is worth going back to. After a bad one, .previous stays as it is.
  if [ "$(cat .good 2>/dev/null)" = "$old" ]; then
    rm -f .previous
    rename running previous
    echo "$old" >.previous
  fi
  back="Quay lại bản chạy tốt gần nhất: deploy/rollback.sh"
  [ -f .previous ] || back="Chưa có bản nào từng chạy tốt để quay lại. Xem mục \"Khi trang không mở được\" trong HUONG_DAN.md."
  (. ./lib.sh && start) || die "bản mới không khỏe. $back"
  ./smoke.sh || die "bản mới có mục KHÔNG ĐẠT ở trên. $back"
  passed
  (. ./lib.sh && schedule) || echo "$unscheduled" # from the disk: the lib.sh read above is of the old version
  limited 120 docker image prune -f --filter label=com.docker.compose.project=panxg >/dev/null || # of older versions
    echo "CHÚ Ý: chưa xóa được các bản dựng cũ. Trang không bị ảnh hưởng, lần cập nhật sau sẽ xóa tiếp."
  echo "XONG. Nếu thấy bản mới có lỗi: deploy/rollback.sh"
}
away swap
