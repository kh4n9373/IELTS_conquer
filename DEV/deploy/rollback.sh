#!/usr/bin/env bash
# Puts back the version that ran before the last update.sh. The database keeps its data and its shape.
set -euo pipefail
cd "$(dirname "$0")"
compose() { docker compose -f compose.yml "$@"; }
die() { echo "DỪNG: $*" >&2; exit 1; }
# The old images stay on the server under another name, so going back needs no build and no Internet.
rename() { local s; for s in migrate api web; do docker tag "panxg-$s:$1" "panxg-$s:$2" || return 1; done; }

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

git checkout -q --detach "$old"
if ! rename previous latest; then # someone deleted them
  compose build || { git checkout -q --detach "$bad"; die "bản cũ không dựng được. Bản đang chạy giữ nguyên."; }
fi
compose up -d --wait --wait-timeout 300 || die "bản cũ cũng không khỏe. Xem mục \"Khi trang không mở được\" trong HUONG_DAN.md."
./smoke.sh || die "bản cũ đã chạy nhưng có mục KHÔNG ĐẠT ở trên."
rm .previous
echo "XONG, đã về bản trước. Đừng chạy update.sh cho tới khi lỗi được sửa: nó sẽ lấy lại bản vừa bỏ."
