#!/usr/bin/env bash
# Puts a backup into an empty copy and starts it: ./restore.sh [--project <name>] <folder of one backup>
# A new server: ./setup.sh --restore <folder>. Refuses a copy that has any data, and deletes nothing.
set -euo pipefail
umask 077
export COMPOSE_PROJECT_NAME=panxg
if [ "${1:-}" = --project ] && [ -n "${2:-}" ]; then COMPOSE_PROJECT_NAME=$2; shift 2; fi
{ [ $# = 1 ] && backup=$(cd "$1" 2>/dev/null && pwd -P); } ||
  { echo "Cách dùng: deploy/restore.sh [--project <tên>] <thư mục của một bản sao lưu>" >&2; exit 2; }
cd "$(dirname "$0")"
. ./backup-lib.sh
name=$(basename "$backup")
all=$(dirname "$backup")

[ -n "$(copies "$all" | grep -x "$name")" ] || die "$backup không phải một bản sao lưu đã xong."
check_copy "$backup" || die "bản sao lưu $name bị hỏng, chưa khôi phục gì."

compose up -d --no-recreate --wait db minio || die "không bật được database và kho file."
[ "$(sql -c "select count(*) from pg_class where relkind in ('r', 'p', 'v', 'm', 'S')
  and relnamespace::regnamespace::text !~ '^(pg_|information_schema)'")" = 0 ] ||
  die "database của $COMPOSE_PROJECT_NAME đã có dữ liệu. Chỉ khôi phục được vào bản trống. Chưa đổi gì."
# Files first and the database in one transaction, so after a failure the same command can run again.
files "$all:ro" "
  list=/backup/$name/SHA256SUMS
  mc mb -q --ignore-existing s/npa-files >/dev/null
  there=\$(mc find s/npa-files)
  for file in \$there; do
    grep -Fq \"  ../files/\${file#s/npa-files/}\" \$list || { echo 'Kho file đã có file không thuộc bản sao lưu này.' >&2; exit 1; }
  done
  sed -n 's#^[0-9a-f]*  ../files/##p' \$list | while read -r key; do
    mc cp -q \"/backup/files/\$key\" \"s/npa-files/\$key\" >/dev/null || exit 1
  done" || die "không khôi phục được file đề. Database chưa đổi."

# npa_owner is always there, and the others after a failed attempt.
sed -E "s/^CREATE ROLE ([a-z_]+);\$/do \$\$ begin if to_regrole('\1') is null then create role \1; end if; end \$\$;/" "$backup/roles.sql" |
  sql >/dev/null || die "không khôi phục được quyền của các role."
compose exec -T db pg_restore -U npa_owner -d npa --single-transaction --exit-on-error <"$backup/db.dump" ||
  die "không khôi phục được database."
want=$(manifest "$backup" counts)
# shellcheck disable=SC2046 # one word per table
got=$(sql -c "$(count_rows $(grep -Eo '"[a-z_.]+"' <<<"$want" | tr -d '"'))") || die "không đếm được số dòng."
[ "$got" = "$want" ] || die "số dòng không khớp.
Lúc sao lưu: $want
Khôi phục:   $got"
echo "Số dòng khớp lúc sao lưu: $got"
# The backup may be from before new-passwords.sh, with a session in it that a thief had made.
end_sessions || die "đã khôi phục dữ liệu nhưng chưa hủy được các phiên đăng nhập cũ."

echo "Đang dựng và chạy..."
# Also runs the migrations, which give npa_app the password of this copy: the backup holds none.
compose up -d --build --wait --wait-timeout 300 || die "đã khôi phục dữ liệu nhưng chưa chạy được."
