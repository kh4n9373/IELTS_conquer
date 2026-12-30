# shellcheck shell=bash
# What setup.sh, update.sh and rollback.sh share. They stand in deploy/ and set -euo pipefail first.
compose() { docker compose -f compose.yml "$@"; }
die() { echo "DỪNG: $*" >&2; exit 1; }

# One of these scripts at a time, until its last child ends. A script that another one calls has the lock already.
lock() {
  [ -z "${PANXG_LOCKED:-}" ] || return 0
  exec 9>.lock
  flock -n 9 || die "đang có lệnh khác chạy trên máy chủ này. Xem nó tới đâu: cat deploy/last-run.log
Chờ nó xong rồi chạy lại."
  export PANXG_LOCKED=1
}

open_attempts() {
  compose exec -T db psql -qtAU npa_owner -d npa \
    -c "select count(*) from attempts where status = 'in_progress'" </dev/null
}

# The images of a version stay on the server under another name, so going back needs no build and no Internet.
rename() { local s; for s in migrate api web; do docker tag "panxg-$s:$1" "panxg-$s:$2" || return 1; done; }

# Replaces the containers. .good names the running version, and only after it has passed every check.
start() {
  rm -f .good
  # A replacement that was killed leaves containers named <old id>_panxg-..., and Compose stumbles over them.
  # The label leaves the copy of restore-drill.sh alone.
  docker ps -aq --filter 'name=^[0-9a-f]{12}_panxg-' --filter label=com.docker.compose.project=panxg | xargs -r docker rm -f >/dev/null
  compose up -d --wait --wait-timeout 300
}
passed() { git rev-parse HEAD >.good; }

# away <function>: runs it to its end, also when this terminal goes away. Its output stays in last-run.log.
away() {
  local job shown="" code=0
  echo "Từ đây lệnh tự chạy tới cùng, kể cả khi mất kết nối. Xem kết quả: cat deploy/last-run.log"
  trap '' HUP INT TERM
  trap - EXIT
  set -m # a process group of its own, which Ctrl+C and a closed window do not reach
  (echo "== ${0##*/}, $(date '+%H:%M %d/%m/%Y %Z')"; "$@") >last-run.log 2>&1 </dev/null &
  job=$!
  set +m
  trap 'kill $shown; echo "Lệnh vẫn đang chạy tiếp. Xem kết quả: cat deploy/last-run.log"; exit 130' HUP INT TERM
  tail -n +1 -f last-run.log 9>&- & # after the trap: a signal ignored here would be ignored by tail too
  shown=$!
  wait "$job" || code=$?
  sleep 1 # tail shows the last lines
  kill "$shown"
  exit "$code"
}
