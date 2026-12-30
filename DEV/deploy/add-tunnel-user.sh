#!/usr/bin/env bash
# On the server: lets the worker on the Mac reach the database and the file store through SSH, and nothing else.
#   deploy/add-tunnel-user.sh 'ssh-ed25519 AAAA...'    `deploy/worker.sh --setup` on the Mac runs this
#   deploy/add-tunnel-user.sh --remove                 takes all of it away again
# Adds one user and the key file of that user. Changes no other user, no setting of sshd and no firewall.
set -euo pipefail
umask 022
cd "$(dirname "$0")"
. ./lib.sh
user=panxg-tunnel note="PANXG worker tunnel" home=${TUNNEL_HOME:-/var/lib/panxg-tunnel}
keys=$home/.ssh/authorized_keys

[ "$(id -u)" = 0 ] || die "cần quyền root. Gõ: sudo -i, vào lại thư mục này rồi chạy lại."
entry=$(getent passwd "$user" || true)
[ -z "$entry" ] || [ "$(cut -d: -f5,6 <<<"$entry")" = "$note:$home" ] ||
  die "máy này đã có người dùng $user do người khác tạo. Chưa làm gì."

if [ "$*" = --remove ]; then
  rm -f "$keys" # first, because the Mac connects again every few seconds
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    getent passwd "$user" >/dev/null || break
    pkill -KILL -u "$user" || true # userdel refuses while a connection of the user is open
    sleep 1
    userdel "$user" 2>/dev/null || true
  done
  ! getent passwd "$user" >/dev/null || die "chưa xóa được người dùng $user. Khóa của máy Mac đã bị gỡ. Chạy lại lệnh này."
  [ ! -d "$home" ] || rmdir "$home/.ssh" "$home"
  echo "XONG: đã xóa người dùng $user và khóa của máy Mac."
  exit
fi

read -r type key _ <<<"${1:-}"
[[ $# = 1 && $type = ssh-ed25519 && $key =~ ^[A-Za-z0-9+/]{68}$ ]] ||
  die "cách dùng: deploy/add-tunnel-user.sh '<khóa công khai, bắt đầu bằng ssh-ed25519>', hoặc --remove"
repo=$(cd ../.. && pwd -P)
[[ $repo =~ ^[A-Za-z0-9/._-]+$ ]] || die "đường dẫn $repo có ký tự lạ. Đặt code ở /opt/panxg."

# The version that runs, as in auto-update.sh: without .good an update is under way, and HEAD names the new one.
version="cat $PWD/.good 2>/dev/null || cat $repo/.git/HEAD"
# A command of the client is ignored: each one runs `version`. permitopen closes every other port, and sshd then
# refuses sockets too. permitlisten has no "none": port 1 belongs to root, so nothing can listen either.
rules="restrict,port-forwarding,permitopen=\"127.0.0.1:15432\",permitopen=\"127.0.0.1:19000\""
rules="$rules,permitlisten=\"127.0.0.1:1\",command=\"$version\""

# No password. /bin/sh, because sshd runs `version` with it. Root owns the folder: the user cannot add a key.
[ -n "$entry" ] ||
  useradd --system --no-create-home --home-dir "$home" --shell /bin/sh --password '*' --comment "$note" "$user"
mkdir -p "$home/.ssh"
echo "$rules $type $key panxg-worker" >"$keys.new"
mv "$keys.new" "$keys"

# Someone else may look after sshd here, so its rules are only shown.
odd=$(sshd -T -C "user=$user,host=localhost,addr=127.0.0.1" 2>/dev/null | grep -E \
  '^(allowusers|allowgroups|denyusers|denygroups|disableforwarding yes|allowtcpforwarding (no|remote)|pubkeyauthentication no|permitopen [^a]|authenticationmethods [^a]|forcecommand [^n])' || true)
[ -z "$odd" ] || echo "CHÚ Ý: SSH của máy này có luật riêng, được giữ nguyên. Worker không nối được thì hỏi người đặt luật:
$odd"
echo "XONG: máy Mac có khóa này chỉ mở được cổng database và kho file."
