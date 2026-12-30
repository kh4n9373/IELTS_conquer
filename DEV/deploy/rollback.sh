#!/usr/bin/env bash
# Puts back the version that last passed its checks before the last update.sh. The database keeps its data and its shape.
set -euo pipefail
cd "$(dirname "$0")"
. ./lib.sh
lock

[ -f .previous ] || die "Chưa có bản trước để quay lại."
[ -z "$(git status --porcelain --untracked-files=no)" ] || die "có file code bị sửa trên máy chủ (xem: git status). Chưa làm gì."
old=$(cat .previous)
bad=$(git rev-parse HEAD)

changes=$(git diff --name-only "$old" "$bad" -- :/DEV/backend/npa_api/migrations)
if [ -n "$changes" ]; then
  echo "Bản sắp bỏ đã thay đổi database. Quay lại không hoàn tác các thay đổi này:"
  echo "$changes"
  echo "Chỉ thêm bảng hay cột thì bản cũ vẫn chạy được. Sửa hay xóa thì bản cũ có thể hỏng, và phải khôi phục từ bản sao lưu."
  echo "Không chắc thì dừng ở đây và hỏi người làm code."
  read -rp "Gõ \"quay lai\" để tiếp tục, Enter để dừng: " answer
  [ "$answer" = "quay lai" ] || die "chưa làm gì."
fi

swap() {
  mkdir -p -m 700 .auto
  # auto-update.sh does not bring it back. After a try that failed, HEAD is the old version: skip has the bad one.
  [ "$bad" = "$old" ] || echo "$bad" >.auto/skip
  git checkout -q --detach "$old"
  if ! rename previous latest; then # someone deleted them
    compose build || { git checkout -q --detach "$bad"; die "bản cũ không dựng được. Bản đang chạy giữ nguyên."; }
  fi
  start || die "bản cũ cũng không khỏe. Xem mục \"Khi trang không mở được\" trong HUONG_DAN.md."
  ./smoke.sh || die "bản cũ đã chạy nhưng có mục KHÔNG ĐẠT ở trên."
  passed
  rm .previous
  [ -f backup.sh ] || echo "CHÚ Ý: bản này KHÔNG sao lưu được, dù lịch hằng đêm vẫn bật. Các bản sao lưu cũ còn nguyên. Lên bản mới càng sớm càng tốt."
  [ -f auto-update.sh ] || echo "CHÚ Ý: bản này chưa biết tự cập nhật, kể cả khi đã bật. Khi có bản sửa thì gõ: deploy/update.sh"
  echo "XONG, đã về bản trước. Đừng chạy update.sh cho tới khi lỗi được sửa: nó sẽ lấy lại bản vừa bỏ. Tự cập nhật thì chỉ lấy bản mới hơn."
}
away swap
