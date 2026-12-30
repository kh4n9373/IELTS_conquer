#!/usr/bin/env bash
# Backs up the running copy: the database, the rights of its roles and every exam file.
# Every night by panxg-backup.timer (see setup.sh), and by update.sh: ./backup.sh [commit that is running]
# Students can save meanwhile: pg_dump only reads.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
. ./backup-lib.sh
dir=${BACKUP_DIR:-/var/backups/panxg}
keep=14
limit=${BACKUP_LIMIT:-1200} # seconds, for everything after the lock
reserve=1048576 # KB left free for the running site
tables="users classes class_members tests test_assets questions assignments attempts attempt_answers
  attempt_comments keys.answer_key_versions keys.grading_runs schema_migrations"

outside_git "$dir"
mkdir -p "$dir/files" # umask: for the owner only, like everything below
# The lock of setup.sh, update.sh and rollback.sh, but this waits for it: a night without a backup is worse
# than a late one. A Mac has no flock, and only tests run this there.
if type flock >/dev/null 2>&1; then lock 1800; fi
# A container that hangs must not keep the lock: whatever asks Docker gets the time that is left, and not the lock.
deadline=$((SECONDS + limit))
within() {
  local left=$((deadline - SECONDS))
  [ "$left" -ge 10 ] || left=10
  if type timeout >/dev/null 2>&1; then set -- timeout --foreground -k 10 "$left" "$@"; fi
  "$@" 9>&-
}
compose() { within docker compose -f compose.yml "$@"; }
commit=${1:-$(git rev-parse HEAD)} # only now: an update may just have ended
# Left by a power cut: copies, and files that mc had not finished. Exact names, in case the folder is not ours.
find "$dir/" -maxdepth 1 -type d -name '[0-9]*T[0-9]*Z.partial' -exec rm -rf {} +
find "$dir/files/" -path '*/files/tests/*/*' -type f \
  -name '[0-9a-f]*-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-*-*-[0-9a-f]*' ! -name '*.*' -delete

new=$dir/$(date -u +%Y%m%dT%H%M%SZ).partial
done=
finish() {
  [ -z "$done" ] || return 0
  within docker rm -f "$files_name" >/dev/null 2>&1 || true # it goes on when only its client was stopped
  rm -rf "$new"
  [ "$SECONDS" -lt "$deadline" ] || echo "Dừng vì quá $((limit / 60)) phút: database hoặc kho file không trả lời." >&2
  echo "SAO LƯU LỖI, không có bản mới. Các bản trước còn nguyên." >&2
}
trap finish EXIT
trap 'exit 130' INT TERM HUP

need=$(sql -c "select $reserve + pg_database_size('npa') / 1024
  + greatest(0, (select coalesce(sum(byte_size), 0) from test_assets) / 1024 - $(du -sk "$dir/files" | cut -f1))::bigint") ||
  die "database không trả lời."
free=$(df -Pk "$dir" | awk 'NR == 2 { print $4 }')
[ "$free" -ge "$need" ] || die "ổ đĩa sắp đầy: còn $((free / 1024)) MB, cần $((need / 1024)) MB."
mkdir "$new"

# One transaction sees the counts, the list of files and the dump, whatever is saved meanwhile.
# Its output: the counts on the first line, one line per file, an empty line, the dump.
# shellcheck disable=SC2086 # one word per table
sql <<SQL | {
begin isolation level repeatable read read only;
$(count_rows $tables)
select sha256 || '  ../files/' || storage_key from test_assets order by storage_key;
\echo
select pg_export_snapshot() as snapshot \gset
\setenv SNAPSHOT :snapshot
\! pg_dump -U npa_owner -d npa -Fc --snapshot="\$SNAPSHOT" </dev/null
\if :SHELL_ERROR
  do \$\$ begin raise exception 'pg_dump failed'; end \$\$;
\endif
commit;
SQL
  IFS= read -r counts
  printf '{\n  "created_at": "%s",\n  "commit": "%s",\n  "counts": %s\n}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$commit" "$counts" >"$new/manifest.json"
  while IFS= read -r line && [ -n "$line" ]; do echo "$line"; done >"$new/files"
  cat >"$new/db.dump"
} || die "không chép được database."
compose exec -T db pg_dumpall -U npa_owner --roles-only --no-role-passwords >"$new/roles.sql" ||
  die "không chép được quyền của các role."
compose exec -T db pg_restore -f /dev/null <"$new/db.dump" || die "bản chép database không đọc lại được."

# After the dump, so it has every file the dump names. A name never gets another content: only new files
# are copied, and none is overwritten.
files "$dir" "sed 's#^[0-9a-f]*  ../files/##' '/backup/${new##*/}/files' | while read -r key; do
    [ -f \"/backup/files/\$key\" ] || mc cp -q \"s/npa-files/\$key\" \"/backup/files/\$key\" >/dev/null || exit 1
  done" || die "không chép được file đề."

(cd "$new" && sha db.dump roles.sql manifest.json && cat files) >"$new/SHA256SUMS"
rm "$new/files"
check_copy "$new" || die "bản vừa chép không đủ. Chạy lại; vẫn lỗi ở một file trong files/ thì xóa file đó rồi chạy lại."
sync
mv "$new" "${new%.partial}"
done=1

made=$(basename "${new%.partial}")
newest=$(copies "$dir" | tail -1)
if [ "$newest" = "$made" ]; then
  copies "$dir" | sort -r | tail -n +$((keep + 1)) | while read -r old; do rm -rf "${dir:?}/$old"; done
else # by name this copy, or a good older one, would go first
  echo "CHÚ Ý: có bản sao lưu ghi ngày ở tương lai ($newest), do đồng hồ từng sai. Chưa xóa bản cũ nào.
Xem đồng hồ có đúng không (gõ: date), rồi xóa các thư mục có ngày ở tương lai trong $dir." >&2
fi
echo "XONG: ${new%.partial} ($(du -sh "${new%.partial}" | cut -f1 | tr -d ' '); mọi file đề: $(du -sh "$dir/files" | cut -f1 | tr -d ' '))"
