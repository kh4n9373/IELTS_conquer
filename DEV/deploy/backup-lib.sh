# Shared by the scripts that back up and restore: `. ./backup-lib.sh`
# shellcheck shell=bash
. ./lib.sh
export COMPOSE_PROGRESS=quiet
sql() { compose exec -T db psql -qtAX -v ON_ERROR_STOP=1 -U npa_owner -d npa "$@"; }
sha() { if type sha256sum >/dev/null 2>&1; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }

# Everyone has to sign in again, and no link that sets a password works any more.
end_sessions() {
  sql -c "update sessions set revoked_at = now() where revoked_at is null" \
    -c "update password_resets set used_at = now() where used_at is null"
}

# The names of the finished copies in a folder, oldest first.
copies() { find "$1/" -maxdepth 1 -type d 2>/dev/null | sed 's#.*/##' | grep -Ex '[0-9]{8}T[0-9]{6}Z' | sort || true; }

# A backup holds student data and answer keys, and the repository is public. The folder may not exist yet.
outside_git() {
  local at=$1
  # A name through a missing folder and back out would get past the search below.
  case $at/ in */../*) die "thư mục sao lưu không được có .. trong đường dẫn: $at" ;; /*) ;; *) die "thư mục sao lưu phải là đường dẫn đầy đủ, bắt đầu bằng /: $at" ;; esac
  while [ ! -d "$at" ]; do at=$(dirname "$at"); done
  at=$(cd "$at" && pwd -P)
  while [ "$at" != / ]; do
    [ ! -e "$at/.git" ] || die "$1 nằm trong repo Git $at. Bản sao lưu có dữ liệu học viên và đáp án: chọn thư mục khác."
    at=$(dirname "$at")
  done
}

# One line: how many rows each table has.
count_rows() { # count_rows <table>...
  local table parts=
  for table; do parts="$parts${parts:+, }'$table', (select count(*) from $table)"; done
  echo "select json_build_object($parts);"
}
# The value of one line of a manifest, without the quotes of a text.
manifest() { sed -nE "s/^ *\"$2\": \"?(.*[^\",])\"?,?\$/\1/p" "$1/manifest.json"; }

# Whether a copy is whole: every part and every exam file it names is there, with the right content.
check_copy() (
  cd "$1" || exit 1
  wrong() { echo "$1" >&2; exit 1; }
  for part in db.dump roles.sql manifest.json; do
    grep -Eqx "[0-9a-f]{64}  $part" SHA256SUMS || wrong "SHA256SUMS thiếu hoặc không có dòng của $part"
  done
  # A list that was cut short would check less and still pass.
  named=$(grep -Ecx '[0-9a-f]{64}  \.\./files/[^ ]+' SHA256SUMS || true)
  expected=$(manifest . counts | sed -n 's/.*"test_assets" : \([0-9]*\).*/\1/p')
  [ "$named" = "$expected" ] || wrong "danh sách có $named file đề, database có ${expected:-không rõ}"
  out=$(LC_ALL=C sha -c SHA256SUMS 2>&1) || wrong "Thiếu hoặc hỏng:
$(grep -v ': OK$' <<<"$out")"
)

# Runs commands of the MinIO client `mc` over a backup folder, as the user of this script. `s` is the file store.
# The keys stay in the environment: a command line can be read by every user of the machine.
files_name=${COMPOSE_PROJECT_NAME:-panxg}-files
files() { # files <folder>[:ro] <commands>
  docker rm -f "$files_name" >/dev/null 2>&1 || true # left by a kill
  compose run --name "$files_name" --rm --no-deps -T --user "$(id -u):$(id -g)" -v "${1%:ro}:/backup$([ "$1" = "${1%:ro}" ] || echo :ro)" \
    -e MC_CONFIG_DIR=/tmp/mc --entrypoint /bin/sh minio-init -ec "umask 077
      export MC_HOST_s=\"http://\$S3_ACCESS_KEY:\$S3_SECRET_KEY@minio:9000\"
      $2" </dev/null
}
