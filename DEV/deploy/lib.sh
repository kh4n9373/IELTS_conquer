# shellcheck shell=bash
# What setup.sh, update.sh and rollback.sh share. They stand in deploy/ and set -euo pipefail first.
compose() { docker compose -f compose.yml "$@"; }
die() { echo "DỪNG: $*" >&2; exit 1; }

# One of these scripts at a time, until its last child ends. A script that another one calls has the lock already.
lock() { # lock [seconds to wait]
  [ -z "${PANXG_LOCKED:-}" ] || return 0
  local other group how=(-n)
  [ $# = 0 ] || how=(-w "$1")
  exec 9>>.lock
  if ! flock "${how[@]}" 9; then
    read -r other group <.lock || true
    [ "$other" != backup.sh ] || die "đang có lệnh khác chạy: deploy/backup.sh, sao lưu. Chờ vài phút rồi chạy lại lệnh này.
Xem nó tới đâu: journalctl -u panxg-backup -n 20
Cần làm ngay thì dừng nó: systemctl stop panxg-backup (chạy bằng tay thì bấm Ctrl+C ở cửa sổ đó)"
    # Its whole process group, like Ctrl+C: a build left behind would replace the images that its script put back.
    # The swap has a group of its own. When only that is left there is nothing to stop. 0 and 1 are not a script.
    if [[ $group =~ ^[1-9][0-9]+$ ]] && kill -0 -- "-$group" 2>/dev/null; then
      die "đang có lệnh khác chạy, hoặc đang chờ trả lời ở một cửa sổ khác: deploy/$other
Còn cửa sổ đó thì trả lời nó, hoặc bấm Ctrl+C ở đó. Không còn thì gõ đúng dòng này:
kill -HUP -- -$group
Phần thay bản đã bắt đầu thì vẫn tự chạy tới cùng: cat deploy/last-run.log
Rồi chạy lại lệnh này."
    fi
    die "đang có lệnh khác chạy: deploy/$other. Nó tự chạy tới cùng. Chờ vài phút rồi chạy lại lệnh này.
Xem nó tới đâu: cat deploy/last-run.log"
  fi
  echo "${0##*/} $(ps -o pgid= -p $$ | tr -d ' ')" >.lock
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
  docker ps -aq --filter label=com.docker.compose.project=panxg --filter 'name=^[0-9a-f]{12}_panxg-' | xargs -r docker rm -f >/dev/null
  compose up -d --wait --wait-timeout 300
}
passed() { git rev-parse HEAD >.good; }

# Installs what the server runs by itself, or brings it to this version. A night missed while the server was
# off is made up at the next start, when the database may need a few minutes: hence the retries.
schedule() {
  local units=${SYSTEMD_DIR:-/etc/systemd/system}
  cat >"$units/panxg-backup.service" <<UNIT || return
[Unit]
Description=Backup of PANXG English
After=docker.service
StartLimitIntervalSec=12h
StartLimitBurst=6
[Service]
Type=oneshot
ExecStart="$PWD/backup.sh"
TimeoutStartSec=70min
Restart=on-failure
RestartSec=5min
UNIT
  cat >"$units/panxg-backup.timer" <<'UNIT' || return
[Unit]
Description=Backup of PANXG English every night
[Timer]
OnCalendar=*-*-* 02:30:00 Asia/Ho_Chi_Minh
Persistent=true
[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload && systemctl enable -q --now panxg-backup.timer
}

# away <function>: runs it to its end, also when this terminal goes away. Its output stays in last-run.log.
away() {
  local job code=0
  echo "Từ đây lệnh tự chạy tới cùng, kể cả khi mất kết nối. Xem kết quả: cat deploy/last-run.log"
  trap '' HUP INT TERM
  trap - EXIT
  : >last-run.log
  chmod 600 last-run.log
  set -m # a process group of its own, which Ctrl+C and a closed window do not reach
  (echo "== ${0##*/}, $(date '+%H:%M %d/%m/%Y %Z')"; "$@") >>last-run.log 2>&1 </dev/null &
  job=$!
  set +m
  trap 'echo "Lệnh vẫn đang chạy tiếp. Xem kết quả: cat deploy/last-run.log"; exit 130' HUP INT TERM
  exec 8<last-run.log # each `cat` goes on where the one before it stopped
  while kill -0 "$job" 2>/dev/null; do cat <&8; sleep 1; done
  wait "$job" || code=$?
  cat <&8
  exit "$code"
}
