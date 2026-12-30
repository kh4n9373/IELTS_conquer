#!/usr/bin/env bash
# On the Mac: reads the test files that teachers upload to the server, through an SSH tunnel. Guide: HUONG_DAN.md
#   deploy/worker.sh --setup root@IP    once, and again after the server, its domain or its passwords changed
#   deploy/worker.sh                    works until Ctrl+C
set -euo pipefail
umask 077
cd "$(dirname "$0")"
. ./lib.sh
key=$HOME/.ssh/panxg-tunnel
ssh_options=(
  -i "$key" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 -o ForwardAgent=no -o ForwardX11=no
  # These two end a connection that died while the Mac slept. Otherwise it would hang.
  -o ServerAliveInterval=15 -o ServerAliveCountMax=3
)
own=(GEMINI_API_KEY GEMINI_MODEL GROQ_API_KEY GROQ_MODEL AI_EXPLANATIONS) # typed in on the Mac
setting() { [ ! -f worker.env ] || sed -n "s/^$1=//p" worker.env; }

# The names of what is missing or has a wrong form in worker.env. Never a value.
wrong_settings() {
  [[ $(setting HOST) =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ ]] || echo HOST
  [[ $(setting PUBLIC_URL) =~ ^https://[a-z0-9.-]+(:[0-9]+)?$ ]] || echo PUBLIC_URL
  local name
  for name in APP_DB_PASSWORD S3_ACCESS_KEY S3_SECRET_KEY; do
    [[ $(setting "$name") =~ ^[0-9a-f]{32,}$ ]] || echo "$name"
  done
  [[ $(setting GEMINI_API_KEY) =~ ^[A-Za-z0-9._-]+$ ]] || echo GEMINI_API_KEY
}

if [ "${1:-}" = --setup ]; then
  server=${2:-}
  [[ $# = 2 && $server =~ ^([A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9.-]*$ ]] ||
    { echo "Cách dùng: deploy/worker.sh --setup root@<IP máy chủ>" >&2; exit 2; }
  there=/opt/panxg/DEV/deploy
  mkdir -p "${key%/*}"
  [ -f "$key" ] || ssh-keygen -q -t ed25519 -N '' -C panxg-worker -f "$key"
  # The only two steps with the key of the administrator.
  ssh -n "$server" "sudo -n $there/add-tunnel-user.sh '$(cat "$key.pub")'" ||
    die "chưa thêm được khóa của worker vào máy chủ. Xem lỗi ở trên. Máy chủ phải có bản mới nhất: deploy/update.sh"
  values=$(ssh -n "$server" "sudo -n sed -nE '/^(PUBLIC_URL|APP_DB_PASSWORD|S3_ACCESS_KEY|S3_SECRET_KEY)=/p' $there/.env") ||
    die "không đọc được cài đặt trên máy chủ. Xem lỗi ở trên."
  IFS= read -rsp "Dán GEMINI_API_KEY (không hiện gì khi dán$([ -z "$(setting GEMINI_API_KEY)" ] || echo ", Enter để giữ khóa đang có")): " gemini || true
  echo
  gemini=${gemini:-$(setting GEMINI_API_KEY)}
  {
    echo "# Written by deploy/worker.sh --setup. Holds secrets: never commit it, never paste it into a chat."
    printf 'HOST=%s\n%s\nGEMINI_API_KEY=%s\n' "${server#*@}" "$values" "$gemini"
    for name in "${own[@]:1}"; do printf '%s=%s\n' "$name" "$(setting "$name")"; done
  } >new.worker.env # a name that Git ignores
  mv new.worker.env worker.env
  wrong=$(wrong_settings)
  [ -z "$wrong" ] || die "deploy/worker.env thiếu hoặc sai: ${wrong//$'\n'/, }. Chạy lại lệnh này."
  ssh "${ssh_options[@]}" "panxg-tunnel@${server#*@}" version >/dev/null ||
    die "đã cài nhưng khóa của worker chưa vào được máy chủ. Xem lỗi ở trên."
  echo "XONG. Chạy worker: deploy/worker.sh"
  exit
fi
[ $# = 0 ] || { echo "Cách dùng: deploy/worker.sh, hoặc deploy/worker.sh --setup root@<IP máy chủ>" >&2; exit 2; }

again="chạy: deploy/worker.sh --setup root@<IP máy chủ>"
[ -f worker.env ] || die "máy Mac này chưa được cài để đọc đề cho máy chủ. Hãy $again"
chmod 600 worker.env
wrong=$(wrong_settings)
[ -z "$wrong" ] || die "deploy/worker.env thiếu hoặc sai: ${wrong//$'\n'/, }. Worker chưa chạy, chưa đọc file nào. Hãy $again"
echo "Worker nối tới TRANG THẬT: $(setting PUBLIC_URL)"
if [ "$(setting AI_EXPLANATIONS)" = 1 ]; then echo "Viết Lời giải thích: BẬT, tốn tiền AI."; else echo "Viết Lời giải thích: tắt. Chỉ đọc file đề."; fi
[ -x ../ocr/.venv/bin/python ] && [ -d ../ocr/home/models ] ||
  die "máy Mac này chưa cài MinerU. Làm theo mục \"Read scans on this machine\" trong DEV/README.md."
type uv >/dev/null 2>&1 || die "máy Mac này chưa cài uv. Xem mục \"Run locally\" trong DEV/README.md."
[ -z "$(git status --porcelain -- ../backend/npa_api)" ] ||
  die "có file code đang sửa dở trong DEV/backend/npa_api. Worker ghi thẳng vào database thật nên chỉ chạy code đã merge."
mine=$(git rev-parse HEAD) # what the worker loads now, whatever branch this folder is on later
(cd ../backend && uv sync -q --locked --inexact) || die "không cài được thư viện của worker. Xem lỗi ở trên."

tmp=$(mktemp -d /tmp/panxg-worker.XXXXXX) # not $TMPDIR: the path of a socket must be short
socket=$tmp/s worker='' tunnel=''
stop() {
  trap '' INT TERM HUP
  # A file that is being read is left as after a power cut: it is read again when its 15 minutes are over.
  [ -z "$worker" ] || kill -KILL -- "-$worker" 2>/dev/null || true
  [ -z "$tunnel" ] || kill -- "-$tunnel" 2>/dev/null || true
  wait $worker $tunnel 2>/dev/null || true
  rm -f "$socket" "$tmp/error"
  rmdir "$tmp"
}
trap stop EXIT
trap 'exit 130' INT TERM HUP

at=panxg-tunnel@$(setting HOST)
keep_tunnel() {
  while :; do
    rm -f "$socket"
    ssh -N -o ControlMaster=yes -o ControlPersist=no -o ControlPath="$socket" -o ExitOnForwardFailure=yes \
      -L 127.0.0.1:25432:127.0.0.1:15432 -L 127.0.0.1:29000:127.0.0.1:19000 \
      "${ssh_options[@]}" "$at" </dev/null 2>"$tmp/error" || true
    # Trying again would not help, and could get this address blocked.
    ! grep -Eq 'Permission denied|Host key verification failed|Address already in use' "$tmp/error" || exit 1
    sleep 10 # a firewall may refuse more than 5 connections in 30 seconds
  done
}
# The commit that the server runs, or nothing. Over the open tunnel, so it is not one more login.
server_version() {
  local out
  out=$(ssh -o ControlMaster=no -o ControlPath="$socket" "${ssh_options[@]}" "$at" version </dev/null 2>/dev/null) || true
  [[ ! $out =~ ^[0-9a-f]{40}$ ]] || echo "$out"
}
name() { git log -1 --format='%h, ngày %cs' "$1" 2>/dev/null || echo "${1:0:7}"; }
# The worker writes into the database itself, so its code must know the same tables as the server.
fits() { # fits <commit of the server>: 0 yes, 1 a migration lies between, 2 not known
  [ "$1" != "$mine" ] || return 0
  git cat-file -e "$1" 2>/dev/null ||
    GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=20" \
      git -c http.lowSpeedLimit=1 -c http.lowSpeedTime=30 fetch -q origin main </dev/null 2>/dev/null || true
  git cat-file -e "$1" 2>/dev/null || return 2
  git diff --quiet "$1" "$mine" -- :/DEV/backend/npa_api/migrations || return 1
}
get_main="Gõ ở máy Mac: git switch main && git pull
Rồi chạy lại: deploy/worker.sh"
misfit() { # misfit <commit of the server>
  echo "database của máy chủ (bản $(name "$1")) khác với code trên máy Mac này (bản $(name "$mine")), nên worker không được ghi vào."
  if git merge-base --is-ancestor "$1" "$mine"; then
    echo "Máy Mac đang mới hơn. Chờ máy chủ cập nhật xong (ở máy chủ: deploy/auto-update.sh --status), rồi chạy lại: deploy/worker.sh"
  else
    echo "$get_main"
  fi
}
# Runs a program of the backend with the settings of the server only. Nothing of this terminal gets in, which may
# have the .env of the development copy loaded, and no secret is in a command line.
with_server() { # with_server <command, from DEV/backend>
  local name
  for name in $(compgen -e); do
    case $name in HOME | PATH | USER | TMPDIR | LANG) ;; *) unset "$name" ;; esac
  done
  for name in "${own[@]}"; do export "$name=$(setting "$name")"; done
  # The server ends what a Mac that went to sleep left open: a lock after 1 minute, a connection after 30.
  local limits="-c%20idle_in_transaction_session_timeout%3D60s%20-c%20idle_session_timeout%3D30min"
  DATABASE_URL="postgres://npa_app:$(setting APP_DB_PASSWORD)@127.0.0.1:25432/npa?options=$limits"
  S3_ENDPOINT=http://127.0.0.1:29000 S3_BUCKET=npa-files
  S3_PUBLIC_ENDPOINT=$(setting PUBLIC_URL) S3_ACCESS_KEY=$(setting S3_ACCESS_KEY) S3_SECRET_KEY=$(setting S3_SECRET_KEY)
  export DATABASE_URL S3_ENDPOINT S3_BUCKET S3_PUBLIC_ENDPOINT S3_ACCESS_KEY S3_SECRET_KEY
  cd ../backend
  exec "$@"
}
# Before the first job: with a wrong password each file would fail three times and show the teacher an error.
try_server='
import os, sys, tempfile
from pathlib import Path
import psycopg
from botocore.exceptions import ClientError
from npa_api.shared.infrastructure.storage import create_store

def fail(what, err):  # only the type: the text may hold the address with its password
    sys.exit(f"{what} ({type(err).__name__})")

try:
    psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=20).close()
except psycopg.Error as err:
    fail("database", err)
try:
    with tempfile.TemporaryDirectory() as folder:
        create_store().get("no-such-file", Path(folder) / "x")
except ClientError as err:
    if err.response["Error"]["Code"] != "404":
        fail("kho file", err)
except Exception as err:
    fail("kho file", err)
'

set -m # process groups of their own: Ctrl+C reaches only this script, which stops them in order
keep_tunnel &
tunnel=$!
set +m
for ((i = 0; i < 45; i++)); do
  [ ! -S "$socket" ] && kill -0 "$tunnel" 2>/dev/null || break
  sleep 1
done
if [ ! -S "$socket" ]; then
  ! grep -q 'Address already in use' "$tmp/error" || die "cổng 25432 hoặc 29000 đang bận. Có thể một worker khác đang chạy ở cửa sổ khác."
  die "không nối được tới máy chủ $(setting HOST).
$(tail -n 3 "$tmp/error")"
fi

theirs=$(server_version)
[ -n "$theirs" ] || die "máy chủ chưa có bản nào chạy tốt, hoặc khóa của worker đã cũ. Xem deploy/auto-update.sh --status ở máy chủ, rồi $again"
echo "Bản ở máy chủ:  $(name "$theirs")
Bản ở máy Mac: $(name "$mine")"
code=0
fits "$theirs" || code=$?
case $code in
  0) ;;
  1) die "$(misfit "$theirs")" ;;
  *) die "chưa so được bản ở máy chủ với bản ở máy Mac: GitHub không trả lời, hoặc không có bản đó. Chạy lại sau." ;;
esac
[ "$mine" = "$theirs" ] || git merge-base --is-ancestor "$mine" origin/main || git merge-base --is-ancestor "$mine" "$theirs" ||
  die "code trên máy Mac này chưa được merge, nên không được ghi vào database thật.
$get_main"
[ "$mine" = "$theirs" ] || echo "CHÚ Ý: hai bản khác nhau nhưng cùng một dạng database, worker vẫn chạy được."
problem=$( (with_server .venv/bin/python -c "$try_server") 2>&1) ||
  die "đã vào được máy chủ nhưng không mở được: $(tail -n 1 <<<"$problem")
Trang đang hỏng thì sửa trang trước. Trang vẫn chạy thì $again"

set -m
with_server .venv/bin/npa-worker </dev/null &
worker=$!
caffeinate -i -w "$worker" & # ends with the worker
set +m
echo "Đang chờ file đề. Giữ cửa sổ này mở, đừng gập máy. Dừng: Ctrl+C"

halt() { # nobody may be looking at this window
  osascript -e 'display alert "PANXG: worker đã dừng" message "Máy Mac không còn đọc file đề cho máy chủ. Lý do ở cửa sổ Terminal đang mở deploy/worker.sh." as critical giving up after 36000' >/dev/null 2>&1 &
  die "$*"
}
stopping=
interrupt() {
  [ -z "$stopping" ] || { echo "Dừng ngay. File đang đọc dở sẽ được đọc lại sau tối đa 15 phút, khi có worker chạy."; exit 130; }
  stopping=1
  echo "Đang dừng. Có file đang đọc thì đọc nốt, có thể tới 15 phút. Muốn dừng ngay: Ctrl+C lần nữa."
  kill "$worker" 2>/dev/null || true
}
trap interrupt INT TERM

lost=
for ((second = 1; ; second++)); do
  kill -0 "$worker" 2>/dev/null || break
  sleep 1 || true
  if ! kill -0 "$tunnel" 2>/dev/null; then
    halt "máy chủ không còn nhận kết nối của worker.
$(tail -n 3 "$tmp/error")"
  elif [ ! -S "$socket" ]; then
    [ -n "$lost" ] || echo "$(date +%H:%M) Mất kết nối tới máy chủ. Đang tự nối lại, không cần làm gì."
    lost=1
    continue
  elif [ -n "$lost" ]; then
    echo "$(date +%H:%M) Đã nối lại."
    lost=
  fi
  [ $((second % ${VERSION_EVERY:-60})) = 0 ] || continue
  now=$(server_version)
  [ -n "$now" ] && [ "$now" != "$theirs" ] || continue
  code=0
  fits "$now" || code=$?
  case $code in
    0) theirs=$now; echo "$(date +%H:%M) Máy chủ chuyển sang bản $(name "$now"). Database cùng dạng, worker chạy tiếp." ;;
    1) halt "$(misfit "$now")" ;;
  esac # 2: asked again in a minute
done
code=0
wait "$worker" 2>/dev/null || code=$?
[ -n "$stopping" ] || halt "worker tự dừng (mã $code). Xem lỗi ở trên."
echo "Đã dừng worker và đường hầm."
