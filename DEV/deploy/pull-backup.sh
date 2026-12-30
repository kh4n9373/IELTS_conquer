#!/usr/bin/env bash
# On the Mac: copies the backups of the server to ~/PANXG-backup and checks the newest one.
#   deploy/pull-backup.sh root@IP              once, now
#   deploy/pull-backup.sh --install root@IP    now, then every day at 9:00 and after each login
# Deletes nothing on either side, and never overwrites a file on the Mac: that one may be the last good one.
# Sudo on the server, because only its owner can read the folder there.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
. ./backup-lib.sh
mode=
case ${1:-} in --install | --daily) mode=$1; shift ;; esac
server=${1:-}
[[ $# = 1 && $server =~ ^[A-Za-z0-9_][A-Za-z0-9_.@-]*$ ]] ||
  { echo "Cách dùng: deploy/pull-backup.sh [--install] root@<IP máy chủ>" >&2; exit 2; }
to=${PANXG_BACKUP:-$HOME/PANXG-backup}
from=/var/backups/panxg
# A connection that died ends after a minute. Otherwise the daily run would wait forever, and say nothing.
ssh="ssh -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
on_server() { $ssh "$server" "$@"; }

finish() {
  code=$?
  [ $code != 0 ] || return 0
  echo "SAO LƯU VỀ MAC CHƯA ĐẠT ($(date '+%d/%m/%Y %H:%M')). Xem dòng DỪNG ở trên." >&2
  # Nobody reads the output of the daily run, so it puts a window on the screen.
  [ "$mode" != --daily ] || osascript -e 'display alert "PANXG: sao lưu chưa đạt" message "Bản sao lưu của máy chủ chưa về Mac này hoặc đã quá cũ. Mở file ~/Library/PANXG/pull-backup.log để xem lý do." as critical giving up after 36000' >/dev/null
  exit "$code"
}
trap finish EXIT

outside_git "$to"
[[ $(fdesetup status 2>/dev/null) == *'FileVault is On'* ]] ||
  echo "CHÚ Ý: FileVault chưa bật. Ai lấy được máy Mac này sẽ đọc được dữ liệu học viên. Bật ở System Settings > Privacy & Security." >&2
if [ "$mode" = --daily ]; then # after a wake-up or a login the network needs a moment
  for _ in 1 2 3 4 5 6 7 8 9; do ! on_server true 2>/dev/null || break; sleep 60; done
fi

newest=$(on_server "sudo -n ls $from" | grep -Ex '[0-9]{8}T[0-9]{6}Z' | sort | tail -1) ||
  die "không vào được $server bằng khóa SSH, hoặc máy chủ chưa có bản sao lưu nào."
mkdir -p "$to"
chmod 700 "$to"
# Before the copying, so that all of it has to arrive.
sums=$(on_server "sudo -n sh -c 'cd $from && find . -type f ! -path \"*.partial/*\" -exec sha256sum {} +'") ||
  die "không đọc được các bản sao lưu trên máy chủ."
# A file gets its name when it is complete, so one that has its name here is never half of an interrupted pull.
rsync -rt --ignore-existing --exclude='*.partial' --rsync-path='sudo -n rsync' -e "$ssh" \
  "$server:$from/" "$to/" || die "chép về bị ngắt. Chạy lại lệnh này để chép tiếp."
check_copy "$to/$newest" || die "bản $newest ở Mac bị hỏng. Chuyển file hỏng nêu trên ra khỏi $to (đừng xóa) rồi chạy lại.
Chạy lại vẫn báo thế thì bản trên máy chủ cũng hỏng: chạy deploy/backup.sh ở máy chủ rồi kéo lại."
differs=$(cd "$to" && LC_ALL=C sha -c /dev/stdin <<<"$sums" 2>&1) || die "có file ở máy chủ khác file ở Mac, hoặc chưa về Mac:
$(grep -v ': OK$' <<<"$differs")
File đã có ở Mac được giữ nguyên, KHÔNG bị ghi đè. Đừng xóa nó. Xem mục 12 trong HUONG_DAN.md."

in_hours() { date -u -v"$1H" +%Y%m%dT%H%M%SZ 2>/dev/null || date -u -d "$1 hours" +%Y%m%dT%H%M%SZ; } # macOS, Linux
oldest=$(in_hours -26) latest=$(in_hours +1)
[[ $oldest =~ ^[0-9]{8}T && $latest =~ ^[0-9]{8}T ]] || die "không tính được giờ trên máy Mac này."
[[ ! $newest < $oldest ]] ||
  die "BẢN MỚI NHẤT TRÊN MÁY CHỦ ĐÃ CŨ HƠN 26 GIỜ ($newest, giờ UTC). Máy chủ không còn sao lưu. Xem mục 12 trong HUONG_DAN.md."
[[ ! $newest > $latest ]] || die "bản mới nhất ghi giờ ở tương lai ($newest, giờ UTC). Đồng hồ của máy chủ hoặc máy Mac bị sai."

if [ "$mode" = --install ]; then
  # A copy of the scripts: the ones in the repository come and go with its branches.
  home=$HOME/Library/PANXG job=vn.panxg.pull-backup
  plist=$HOME/Library/LaunchAgents/$job.plist
  mkdir -p "$home" "$HOME/Library/LaunchAgents"
  cp pull-backup.sh backup-lib.sh lib.sh "$home/"
  cat >"$plist" <<XML
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$job</string>
  <key>ProgramArguments</key><array>
    <string>$home/pull-backup.sh</string><string>--daily</string><string>$server</string>
  </array>
  <key>EnvironmentVariables</key><dict><key>PANXG_BACKUP</key><string>$to</string></dict>
  <key>RunAtLoad</key><true/>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>$home/pull-backup.log</string>
  <key>StandardErrorPath</key><string>$home/pull-backup.log</string>
</dict></plist>
XML
  launchctl bootout "gui/$(id -u)/$job" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$plist" || die "không cài được lịch hằng ngày."
  echo "Đã cài: tự chạy mỗi ngày lúc 9:00 và sau mỗi lần đăng nhập vào Mac."
fi
echo "XONG ($(date '+%d/%m/%Y %H:%M')): $to/$newest"
