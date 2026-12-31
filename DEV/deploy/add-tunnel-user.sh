#!/usr/bin/env bash
# On the server: lets the worker on the Mac reach the database and the file store through SSH, and nothing else.
#   deploy/add-tunnel-user.sh 'ssh-ed25519 AAAA...'    `deploy/worker.sh --setup` on the Mac runs this, and
#                                                      sends the password of the worker's database role
#   deploy/add-tunnel-user.sh --remove                 takes all of it away again
# Adds one user, its folder, a limit for that user and one database role. Changes no other user, no setting of
# sshd and no firewall. Why it is built like this: docs/adr/0005-worker-o-may-mac-qua-ssh.md
set -euo pipefail
umask 022
cd "$(dirname "$0")"
. ./backup-lib.sh
user=panxg-tunnel note="PANXG worker tunnel" home=${TUNNEL_HOME:-/var/lib/panxg-tunnel}
units=${SYSTEMD_DIR:-/etc/systemd/system}

[ "$(id -u)" = 0 ] || die "cần quyền root. Gõ: sudo -i, vào lại thư mục này rồi chạy lại."
entry=$(getent passwd "$user" || true)
[ -z "$entry" ] || [ "$(cut -d: -f5,6 <<<"$entry")" = "$note:$home" ] ||
  die "máy này đã có người dùng $user do người khác tạo. Chưa làm gì."
slice() { echo "$units/user-$(id -u "$user").slice.d"; }

if [ "$*" = --remove ]; then
  rm -rf "$home" # first, because the Mac connects again every few seconds
  if [ -n "$entry" ]; then
    rm -rf "$(slice)"
    systemctl daemon-reload || true
  fi
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    getent passwd "$user" >/dev/null || break
    # userdel refuses while a connection is open. By login, not by user number (pkill -u): a process in a
    # container can have the same number, that of the API for one.
    loginctl kill-user --signal=KILL "$user" 2>/dev/null || true
    sleep 1
    userdel "$user" 2>/dev/null || true
  done
  ! getent passwd "$user" >/dev/null || die "chưa xóa được người dùng $user. Khóa của máy Mac đã bị gỡ. Chạy lại lệnh này."
  sql >/dev/null <<'SQL' || die "Khóa của máy Mac đã bị gỡ, nhưng database không trả lời nên chưa xóa được quyền của worker trong đó. Bật lại trang (deploy/setup.sh), rồi chạy lại lệnh này."
do $$ begin
  if to_regrole('npa_worker') is not null then
    perform pg_terminate_backend(pid) from pg_stat_activity where usename = 'npa_worker';
    drop owned by npa_worker;
    drop role npa_worker;
  end if;
end $$;
SQL
  echo "XONG: đã xóa người dùng $user, khóa của máy Mac và quyền của worker trong database."
  exit
fi

read -r type key _ <<<"${1:-}"
[[ $# = 1 && $type = ssh-ed25519 && $key =~ ^[A-Za-z0-9+/]{68}$ ]] ||
  die "cách dùng: deploy/add-tunnel-user.sh '<khóa công khai, bắt đầu bằng ssh-ed25519>', hoặc --remove"
password=
[ -t 0 ] || IFS= read -r password || true
[[ $password =~ ^[0-9a-f]{48}$ ]] ||
  die "lệnh này do deploy/worker.sh --setup ở máy Mac gọi. Đã gọi như vậy thì lấy code mới ở máy Mac (git switch main && git pull) rồi chạy lại."
repo=$(cd ../.. && pwd -P)
[[ $repo =~ ^[A-Za-z0-9/._-]+$ ]] || die "đường dẫn $repo có ký tự lạ. Đặt code ở /opt/panxg."

{ cat worker-role.sql; echo "alter role npa_worker password '$password';"; } | sql >/dev/null ||
  die "chưa tạo được quyền của worker trong database. Trang phải đang chạy: deploy/setup.sh. Chưa đổi gì khác."

# No password. /bin/sh, because sshd runs `tunnel` with it. Root owns the folder: the user cannot change it.
[ -n "$entry" ] ||
  useradd --system --no-create-home --home-dir "$home" --shell /bin/sh --password '*' --comment "$note" "$user"
mkdir -p "$home/.ssh" "$(slice)"
# Each connection is a few processes, also one that only waits. More of them than this end at once.
printf '[Slice]\nTasksMax=60\n' >"$(slice)/panxg.conf"
systemctl daemon-reload
[ -f "$home/host_key" ] || {
  (umask 077 && rm -f "$home/host_key.new"* && ssh-keygen -q -t ed25519 -N '' -C '' -f "$home/host_key.new")
  chgrp "$user" "$home/host_key.new"
  chmod 640 "$home/host_key.new"
  rm "$home/host_key.new.pub"
  mv "$home/host_key.new" "$home/host_key"
}
touch "$home/slot1" "$home/slot2"
echo "$type $key" >"$home/keys"
# The version that runs, as in auto-update.sh: without .good an update is under way, and HEAD names the new one.
cat >"$home/version" <<SH
#!/bin/sh
commit=\$(cat $PWD/.good 2>/dev/null || cat $repo/.git/HEAD)
echo "\$commit \$(git -c safe.directory=$repo -C $repo rev-parse -q --verify "\$commit:DEV/backend/npa_api/migrations")"
SH
# Runs without root, only for a connection that sshd has let in, and only this user can sign in to it.
cat >"$home/sshd_config" <<CONF
HostKey $home/host_key
AuthorizedKeysFile $home/keys
AuthenticationMethods publickey
UsePAM no
PidFile none
LogLevel ERROR
AllowTcpForwarding local
PermitOpen 127.0.0.1:15432 127.0.0.1:19000
AllowStreamLocalForwarding no
AllowAgentForwarding no
X11Forwarding no
PermitTunnel no
PermitTTY no
PermitUserRC no
ForceCommand $home/version
ClientAliveInterval 15
ClientAliveCountMax 3
CONF
# The database takes 100 connections, and one that has not given a password counts too. So: two tunnels at a time
# (the second for a Mac that connects again before the first has timed out), each with at most 40 open files.
cat >"$home/tunnel" <<SH
#!/bin/sh
ulimit -n 40
for slot in 1 2; do
  flock -n -E 75 $home/slot\$slot /usr/sbin/sshd -i -e -f $home/sshd_config
  [ \$? = 75 ] || exit
done
echo "Worker này đang có đủ hai kết nối tới máy chủ. Chờ một phút." >&2
exit 75
SH
chmod 755 "$home/version" "$home/tunnel"
# `restrict` alone: with port-forwarding, sshd would also let -R make any number of socket files in /tmp.
echo "restrict,command=\"$home/tunnel\" $type $key panxg-worker" >"$home/.ssh/authorized_keys.new"
mv "$home/.ssh/authorized_keys.new" "$home/.ssh/authorized_keys"

# Someone else may look after sshd here, so its rules are only shown.
odd=$(sshd -T -C "user=$user,host=localhost,addr=127.0.0.1" 2>/dev/null | grep -E \
  '^(allowusers|allowgroups|denyusers|denygroups|pubkeyauthentication no|authenticationmethods [^a]|forcecommand [^n])' || true)
[ -z "$odd" ] || echo "CHÚ Ý: SSH của máy này có luật riêng, được giữ nguyên. Worker không nối được thì hỏi người đặt luật:
$odd"
echo "XONG: máy Mac có khóa này chỉ mở được cổng database và kho file."
