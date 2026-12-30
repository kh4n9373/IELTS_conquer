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
reserve=1048576 # KB left free for the running site
tables="users classes class_members tests test_assets questions assignments attempts attempt_answers
  attempt_comments keys.answer_key_versions keys.grading_runs schema_migrations"

outside_git "$dir"
mkdir -p "$dir/files"
chmod 700 "$dir"
# The lock of setup.sh, update.sh and rollback.sh, but this waits for it: a night without a backup is worse
# than a late one. update.sh has it already. A Mac has no flock, and only tests run this there.
if [ -z "${PANXG_LOCKED:-}" ] && type flock >/dev/null 2>&1; then
  exec 9>.lock
  flock -w 1800 9 || die "một lệnh khác chạy quá 30 phút chưa xong. Xem: cat deploy/last-run.log"
  export PANXG_LOCKED=1
fi
commit=${1:-$(git rev-parse HEAD)} # only now: an update may just have ended
find "$dir" -maxdepth 1 -name '*Z.partial' -exec rm -rf {} + # left by a power cut
find "$dir/files" -type f ! -name '*.*' -delete                      # the same: a file mc had not finished

new=$dir/$(date -u +%Y%m%dT%H%M%SZ).partial
done=
finish() {
  [ -z "$done" ] || return 0
  rm -rf "$new"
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

copies "$dir" | sort -r | tail -n +$((keep + 1)) | while read -r old; do rm -rf "${dir:?}/$old"; done
echo "XONG: ${new%.partial} ($(du -sh "${new%.partial}" | cut -f1 | tr -d ' '); mọi file đề: $(du -sh "$dir/files" | cut -f1 | tr -d ' '))"
