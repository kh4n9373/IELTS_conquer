# shellcheck shell=bash
# What setup.sh, update.sh, auto-update.sh and rollback.sh share. They stand in deploy/ and set -euo pipefail first.
# Value from the environment first, then the compose env file (.env unless COMPOSE_ENV_FILES overrides it).
env_value() {
  local file=${COMPOSE_ENV_FILES:-.env}
  if [ "${!1+x}" = x ]; then printf '%s\n' "${!1}"
  elif [ -f "$file" ]; then sed -n "s/^$1=//p" "$file"
  fi
}
worker_on() { [ -n "$(env_value GEMINI_API_KEY)" ] && [ -n "$(env_value READER_DB_PASSWORD)" ]; }
compose() {
  local profiles=
  if worker_on; then profiles=worker; fi
  COMPOSE_PROFILES=$profiles docker compose -f compose.yml "$@"
}
die() { echo "DỪNG: $*" >&2; exit 1; }
later() { echo "DỪNG: $*" >&2; exit 75; } # nothing is wrong, only not now: auto-update.sh tries again

setting() { [ ! -f .env ] || sed -n "s/^$1=//p" .env; }
# Whole file at once, so a full disk cannot leave half of it. No secret reaches a command line: printf is built in.
save() (
  umask 077
  { [ ! -f .env ] || grep -v "^$1=" .env || true; printf '%s=%s\n' "$1" "$2"; } >.env.new && mv .env.new .env
)

# For what must not hang: the command and all it started end in time, and it cannot keep the lock.
limited() { # limited <seconds> <command>
  if type timeout >/dev/null 2>&1; then set -- timeout -k 10 "$@"; else shift; fi # a Mac has none: only tests run this there
  "$@" 9>&-
}

# One of these scripts at a time, until its last child ends. A script that another one calls has the lock already.
lock() { # lock [seconds to wait]
  [ -z "${PANXG_LOCKED:-}" ] || return 0
  local other group how=(-n)
  [ $# = 0 ] || how=(-w "$1")
  exec 9>>.lock
  if ! flock "${how[@]}" 9; then
    read -r other group <.lock || true
    [ "$other" != backup.sh ] || later "đang có lệnh khác chạy: deploy/backup.sh, sao lưu. Chờ vài phút rồi chạy lại lệnh này.
Xem nó tới đâu: journalctl -u panxg-backup -n 20
Cần làm ngay thì dừng nó: systemctl stop panxg-backup (chạy bằng tay thì bấm Ctrl+C ở cửa sổ đó)"
    [ "$other" != auto-update.sh ] || later "đang có lệnh khác chạy: deploy/auto-update.sh, máy chủ đang tự cập nhật. Chờ vài phút rồi chạy lại lệnh này.
Xem nó tới đâu: tail deploy/.auto/log
Cần làm ngay thì dừng nó: systemctl stop panxg-auto-update (đã tới phần thay bản thì nó vẫn tự chạy tới cùng)"
    # Its whole process group, like Ctrl+C: a build left behind would replace the images that its script put back.
    # The swap has a group of its own. When only that is left there is nothing to stop. 0 and 1 are not a script.
    if [[ $group =~ ^[1-9][0-9]+$ ]] && kill -0 -- "-$group" 2>/dev/null; then
      later "đang có lệnh khác chạy, hoặc đang chờ trả lời ở một cửa sổ khác: deploy/$other
Còn cửa sổ đó thì trả lời nó, hoặc bấm Ctrl+C ở đó. Không còn thì gõ đúng dòng này:
kill -HUP -- -$group
Phần thay bản đã bắt đầu thì vẫn tự chạy tới cùng: cat deploy/last-run.log
Rồi chạy lại lệnh này."
    fi
    later "đang có lệnh khác chạy: deploy/$other. Nó tự chạy tới cùng. Chờ vài phút rồi chạy lại lệnh này.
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

# A replacement that was killed leaves containers named <old id>_panxg-..., and Compose stumbles over them.
clear_leftovers() {
  docker ps -aq --filter label=com.docker.compose.project=panxg --filter 'name=^[0-9a-f]{12}_panxg-' | xargs -r docker rm -f >/dev/null
}
# Replaces the containers. .good names the running version, and only after it has passed every check.
start() {
  rm -f .good
  clear_leftovers
  # The worker finishes its file while the site still runs: `up` would wait for it with the API off.
  compose stop worker >/dev/null 2>&1 || true # the version of compose.yml may have none
  # Without the profile `up --remove-orphans` leaves an existing worker behind: remove it here.
  worker_on || compose rm -f worker >/dev/null 2>&1 || true
  # Orphans: a worker of the version that rollback.sh takes back.
  compose up -d --wait --wait-timeout 300 --remove-orphans
}
passed() { git rev-parse HEAD >.good; }

# Whole file at once: a full disk must not leave half a unit.
unit() { local to=${SYSTEMD_DIR:-/etc/systemd/system}/$1; cat >"$to.new" && mv "$to.new" "$to"; } # unit <name>
# Installs what the server runs by itself, or brings it to this version. A night missed while the server was
# off is made up at the next start, when the database may need a few minutes: hence the retries.
schedule() {
  unit panxg-backup.service <<UNIT || return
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
  unit panxg-backup.timer <<'UNIT' || return
[Unit]
Description=Backup of PANXG English every night
[Timer]
OnCalendar=*-*-* 02:30:00 Asia/Ho_Chi_Minh
Persistent=true
[Install]
WantedBy=timers.target
UNIT
  # Off until the owner turns the timer on, and calling this again does not change that: HUONG_DAN.md.
  # KillMode: a stop or the time limit must not reach a swap, only the script, which ends the rest itself.
  # LogLevelMax: without it systemd writes three lines for every run that found nothing.
  unit panxg-auto-update.service <<UNIT || return
[Unit]
Description=Update of PANXG English to the newest main
After=docker.service network-online.target
Wants=network-online.target
# After a rollback to a version from before this file.
ConditionPathExists=$PWD/auto-update.sh
[Service]
Type=oneshot
ExecStart="$PWD/auto-update.sh"
Environment=HOME=/root
SuccessExitStatus=75
TimeoutStartSec=1h
KillMode=process
SyslogLevel=notice
LogLevelMax=notice
UNIT
  unit panxg-auto-update.timer <<'UNIT' || return
[Unit]
Description=Update of PANXG English to the newest main, every 5 minutes
[Timer]
OnCalendar=*:0/5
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
