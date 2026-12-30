#!/usr/bin/env bash
# Puts the newest main on this server by itself: panxg-auto-update.timer (see setup.sh) runs it every 5 minutes.
# update.sh and rollback.sh do the work. This decides when, and never tries a bad version twice.
# ./auto-update.sh --status: what runs, how the last time went, and whether the nightly backup works.
set -euo pipefail
cd "$(dirname "$0")"
. ./lib.sh
# from: the commit that ran before an update that has not been judged yet. skip: never to be tried again.
# wait: failed before the swap, rests for 3 hours. last, later: what --status says. log: of the last try.
mkdir -p -m 700 .auto
is() { [ "$(cat "$1" 2>/dev/null)" = "$2" ]; } # is <file> <commit>
name() { git rev-parse --short=7 "$1"; }

say() { # say <last|later> <text>: the log of the timer gets it only when it is news
  [ "$(tail -n +2 ".auto/$1" 2>/dev/null)" = "$2" ] || echo "$2"
  printf '%s\n%s\n' "$(date '+%H:%M %d/%m/%Y %Z')" "$2" >".auto/$1"
  [ "$1" = later ] || rm -f .auto/later
}
reason() { sed -n 's/^DỪNG: //p' .auto/log | tail -1; }

case ${1:-} in
  "") ;;
  --status)
    if systemctl is-active -q panxg-auto-update.timer; then echo "Tự cập nhật: đang BẬT"; else echo "Tự cập nhật: đang TẮT"; fi
    if [ -f .good ]; then checked="đã đạt kiểm tra"; else checked="CHƯA đạt kiểm tra"; fi
    echo "Bản đang chạy: $(git log -1 --format='%h, %s' "$(cat .good 2>/dev/null || echo HEAD)") ($checked)"
    [ -f .good ] || echo "Tự cập nhật ĐANG DỪNG cho tới khi một lệnh deploy/ báo XONG."
    echo "Lần tự cập nhật gần nhất: $(cat .auto/last 2>/dev/null || echo "Chưa có lần nào.")"
    [ ! -f .auto/later ] || echo "Đang có bản mới chờ, hoặc chưa hỏi được: $(cat .auto/later)"
    if ! systemctl is-active -q panxg-backup.timer; then echo "Sao lưu hằng đêm: đang TẮT. Chạy: deploy/setup.sh"
    elif systemctl is-failed -q panxg-backup.service; then echo "Sao lưu hằng đêm: LỖI ở lần gần nhất. Xem: journalctl -u panxg-backup -n 20 -o cat"
    else echo "Sao lưu hằng đêm: đang bật"; fi
    [ ! -f .auto/skip ] || is .auto/skip "$(git rev-parse HEAD)" || echo "Bản sẽ không tự lấy lại: $(name "$(cat .auto/skip)")"
    flock -n .lock true || echo "Đang có lệnh khác chạy: deploy/$(cut -d' ' -f1 .lock)"
    exit ;;
  *) die "cách dùng: deploy/auto-update.sh [--status]" ;;
esac

# Judges an update by what it left behind, so also one whose script was killed: start() removes .good first,
# and only a version that passed its checks gets it back.
judge() { # judge [exit code of update.sh]
  local from new head
  from=$(cat .auto/from) new=$(git rev-parse origin/main) head=$(git rev-parse HEAD)
  if is .good "$head" && [ "$head" != "$from" ]; then
    rm .auto/from
    say last "Đã lên bản $(name "$head")."
  elif [ -f .good ]; then # the swap never began: the site was not touched
    if [ "$head" != "$from" ]; then # killed before update.sh could put these back
      git checkout -q --detach "$from"
      rename running latest
    fi
    rm .auto/from
    if [ "${1:-}" = 75 ]; then say later "$(reason)"; return; fi
    echo "$new" >.auto/wait
    [ -n "${1:-}" ] || echo "DỪNG: lệnh bị dừng giữa chừng." >>.auto/log
    say last "Chưa lên được bản $(name "$new"), trang vẫn chạy bản $(name "$from"). Thử lại sau 3 giờ. Lý do: $(reason)"
    exit 1
  elif [ "$head" = "$from" ]; then # a person took it back before this run, but that version is not well either
    rm .auto/from
    say last "Bản $(name "$head") chưa đạt kiểm tra sau một lệnh gõ tay. Tự cập nhật dừng, chờ người xử lý."
  else
    trap '' TERM # a stop must not end rollback.sh before its swap
    echo "$head" >.auto/skip
    rm .auto/from # once: whatever comes of it, the next run does not do it again
    say last "Bản $(name "$head") không khỏe. Đang quay lại bản trước."
    ./rollback.sh >>.auto/log 2>&1 &
    if wait $!; then
      say last "Bản $(name "$head") không khỏe nên đã tự quay lại bản $(name HEAD). Chỉ thử bản mới hơn."
    else
      say last "Bản $(name "$head") không khỏe và KHÔNG tự quay lại được. Lúc đó trang ở bản $(name HEAD), có thể không dùng được.
Lý do ở cuối file deploy/.auto/log, thường gặp: bản đó đã thay đổi database. Làm theo mục \"Tự cập nhật bị dừng\" trong HUONG_DAN.md."
      exit 1
    fi
  fi
}

nothing_to_do() {
  is .auto/skip "$main" || [ "$main" = "$(git rev-parse HEAD)" ] ||
    { is .auto/wait "$main" && [ -n "$(find .auto/wait -mmin -180)" ]; }
}

# `systemctl stop` and the time limit of the unit reach only this script. It ends its whole group, a running
# build included; update.sh puts the old version back. A swap has a group of its own and goes on to its end.
trap 'kill -HUP 0' TERM

if [ -f .auto/from ]; then
  lock 2>/dev/null
  [ ! -f .auto/from ] || judge
fi
# ls-remote, not fetch: it takes no lock that a person's update.sh may need, and it is not GitHub's API.
if ! main=$(limited 60 git ls-remote origin refs/heads/main 2>/dev/null | cut -f1) || [ -z "$main" ]; then
  say later "GitHub không trả lời, nên chưa biết có bản mới không."
  exit
fi
if nothing_to_do; then rm -f .auto/later; exit; fi
lock 2>/dev/null
! nothing_to_do || exit 0 # a person may have finished something meanwhile
head=$(git rev-parse HEAD)
if ! is .good "$head"; then
  say later "Có bản mới, nhưng bản $(name "$head") đang ở trên máy chưa đạt kiểm tra nên không tự cập nhật. Làm theo mục \"Tự cập nhật bị dừng\" trong HUONG_DAN.md."
  exit
fi

(umask 077; : >.auto/log)
echo "$head" >.auto/from
code=0
./update.sh >>.auto/log 2>&1 & # in the background, because bash answers a signal only during `wait`
wait $! || code=$?
judge "$code"
