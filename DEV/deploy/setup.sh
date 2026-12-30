#!/usr/bin/env bash
# Installs the app on an Ubuntu server. Run it again to change the domain or the Google Client ID, or
# to start everything: it keeps the passwords and the data. Guide: HUONG_DAN.md
# On a new server, with the data of a lost one: ./setup.sh --restore <folder of one backup>
set -euo pipefail
backup=
if [ $# != 0 ]; then
  { [ $# = 2 ] && [ "$1" = --restore ] && backup=$(cd "$2" 2>/dev/null && pwd -P); } ||
    { echo "Cách dùng: deploy/setup.sh [--restore <thư mục của một bản sao lưu>]" >&2; exit 2; }
fi
cd "$(dirname "$0")"
. ./lib.sh
apt() { DEBIAN_FRONTEND=noninteractive apt-get -qq -o DPkg::Lock::Timeout=600 "$@" >/dev/null; }

setting() { [ ! -f .env ] || sed -n "s/^$1=//p" .env; }
# Whole file at once, so a full disk cannot leave half of it. No secret reaches a command line: printf is built in.
save() (
  umask 077
  { [ ! -f .env ] || grep -v "^$1=" .env || true; printf '%s=%s\n' "$1" "$2"; } >.env.new && mv .env.new .env
)

[ "$(id -u)" = 0 ] || die "cần quyền root. Gõ: sudo -i, vào lại thư mục này rồi chạy lại."
lock

old_domain=$(setting SITE_ADDRESS)
read -rp "Tên miền, ví dụ thi.example.com${old_domain:+ (Enter để giữ $old_domain)}: " domain
domain=$(printf %s "${domain:-$old_domain}" | tr '[:upper:]' '[:lower:]' | sed -E 's#^https?://##; s#[/ ]+$##')
[[ $domain =~ ^([a-z0-9-]+\.)+[a-z][a-z0-9-]*[a-z0-9]$ ]] || die "Tên miền không đúng. Chỉ gõ tên, ví dụ thi.example.com"
old_google=$(setting GOOGLE_CLIENT_ID)
read -rp "Google Client ID (${old_google:+đã có, }Enter để bỏ qua): " google
google=${google:-$old_google}
# The value is not repeated: people paste the client secret here.
[[ -z $google || $google =~ ^[a-z0-9-]+\.apps\.googleusercontent\.com$ ]] ||
  die "Client ID không đúng: phải kết thúc bằng .apps.googleusercontent.com. Không dán Client secret vào đây."

if ! type dig ss ufw curl openssl rsync unattended-upgrade >/dev/null 2>&1; then
  echo "Đang cài các công cụ của Ubuntu..."
  apt update
  apt install ca-certificates curl bind9-dnsutils iproute2 openssl rsync ufw unattended-upgrades
fi

ip=$(curl -4fsS --max-time 20 https://1.1.1.1/cdn-cgi/trace | sed -n 's/^ip=//p') || die "máy chủ không ra được Internet."
# Asks outside: /etc/hosts of a server may name itself. A line with ; is a warning, not an answer.
lookup() { dig +short +time=5 "$1" "$domain" @1.1.1.1 | { grep -v '^;' || true; }; }
a=$(lookup A) && aaaa=$(lookup AAAA) || die "không hỏi được DNS. Chạy lại sau một phút."
a=$(grep -E '^[0-9.]+$' <<<"$a" || true)
[ "$a" = "$ip" ] || die "$domain phải trỏ về $ip, hiện là: ${a:-chưa có bản ghi A}.
Ở nơi quản lý tên miền: tạo đúng một bản ghi A có giá trị $ip (Cloudflare: tắt đám mây cam). Chờ 10 phút rồi chạy lại."
! grep -q : <<<"$aaaa" || die "$domain có bản ghi AAAA (IPv6). Xóa bản ghi AAAA, chỉ giữ bản ghi A. Chờ 10 phút rồi chạy lại."

if [ -z "$(compose ps -q --status running web 2>/dev/null)" ]; then
  busy=$(ss -Hltnp '( sport = :80 or sport = :443 )')
  [ -z "$busy" ] || die "cổng 80 hoặc 443 đang bị chương trình khác dùng:
$busy
Tên chương trình nằm trong ngoặc kép. Tắt hẳn nó, ví dụ: systemctl disable --now apache2, rồi chạy lại."
fi

if ! docker compose version >/dev/null 2>&1; then
  read -rp "Máy chưa có Docker. Cài từ download.docker.com? (Enter = cài, n = dừng): " answer
  [ -z "$answer" ] || die "chưa cài gì."
  echo "Đang cài Docker..."
  . /etc/os-release
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" \
    >/etc/apt/sources.list.d/docker.list
  apt update
  apt install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

systemctl enable -q --now docker || die "Docker không chạy được. Xem: journalctl -u docker"

if [ -z "$(setting POSTGRES_PASSWORD)" ] && docker volume inspect panxg_db-data >/dev/null 2>&1; then
  die "đã có dữ liệu nhưng mất file deploy/.env. Mật khẩu mới sẽ không mở được dữ liệu cũ. Tìm lại file đó, đừng xóa gì."
fi

# The first rule of ufw for a TCP port decides: prints its action. "part" when all of them are only for some
# addresses and one of those is an allow. Nothing: no rule.
rule() {
  LC_ALL=C ufw show added | sed "s/ comment .*//" | awk -v port="$1" '
    function fits(spec,   list, ends, i) {
      if (spec !~ /^[0-9:,]+(\/tcp)?$/) return 0
      sub(/\/tcp$/, "", spec)
      for (i = split(spec, list, ","); i; i--) {
        if (split(list[i], ends, ":") == 1) ends[2] = ends[1]
        if (port + 0 >= ends[1] + 0 && port + 0 <= ends[2] + 0) return 1
      }
      return 0
    }
    action || $1 != "ufw" || $3 == "out" || / proto udp/ { next }
    NF == 3 && fits($3) { action = $2; next }
    { for (i = 4; i < NF; i++) if ($i == "port" && $2 == "allow" && fits($(i + 1))) part = "part" }
    END { print action ? action : part }'
}
# Docker opens its own ports past ufw. The database is closed because compose.yml binds it to 127.0.0.1.
ssh_ports=$(
  sshd -T 2>/dev/null | awk '$1 == "port" { print $2 }'
  ss -Hltnp | awk '/"sshd"/ && $4 !~ /^(127|\[::1)/ { sub(/.*:/, "", $4); print $4 }' # set in ssh.socket
) || true
turn_on=
firewall=$(LC_ALL=C ufw status | sed -n 's/^Status: active$/on/p')
if [ -z "$firewall$ssh_ports" ]; then
  echo "CHÚ Ý: không đọc được cổng SSH nên không bật tường lửa, để bạn không bị khóa ngoài."
elif [ -z "$firewall" ] && [ -z "$old_domain" ]; then
  echo "Tường lửa của máy (ufw) đang tắt. Bật lên thì chương trình khác trên máy có thể mất kết nối."
  read -rp "Gõ \"bat\" nếu máy này chỉ chạy PANXG, Enter để giữ nguyên: " answer || true
  [ "$answer" != bat ] || turn_on=1
elif [ -z "$firewall" ]; then
  echo "CHÚ Ý: tường lửa của máy (ufw) đang tắt, giữ nguyên."
fi
if [ -n "$firewall$turn_on" ]; then
  add=
  for port in $(printf '%s\n' 22 80 443 $ssh_ports | awk '!seen[$0]++'); do
    found=$(rule "$port")
    case $found in
      "") add="$add $port" ;;
      allow) ;;
      *) # an owner's rule stays. For SSH it matters only when the firewall is about to go on.
        said="tường lửa của máy (ufw) có luật chặn hoặc giới hạn cổng $port. Luật đó được giữ nguyên. Các luật đang có:
$(LC_ALL=C ufw show added | grep '^ufw ')"
        case " 80 443 ${turn_on:+$ssh_ports }" in
          *[[:space:]]"$port"[[:space:]]*)
            # A site that ran with this rule must come back when it is down, so there it is only said.
            [ -z "$old_domain" ] || { echo "CHÚ Ý: $said"; continue; }
            die "$said
Hỏi người đặt luật đó. Bỏ được thì gõ \"ufw delete\" kèm phần sau chữ ufw của luật, rồi chạy lại." ;;
        esac ;;
    esac
  done
  for port in $add; do ufw allow "$port/tcp" >/dev/null; done
  [ -z "$turn_on" ] || ufw --force enable >/dev/null
fi
timedatectl set-ntp true || echo "CHÚ Ý: chưa bật được đồng bộ giờ. Giờ thi tính theo đồng hồ máy chủ."

# Compose takes these before the ones in .env, which keeps the old ones until the restart is sure.
export SITE_ADDRESS=$domain PUBLIC_URL=https://$domain GOOGLE_CLIENT_ID=$google
for name in POSTGRES_PASSWORD APP_DB_PASSWORD S3_ACCESS_KEY S3_SECRET_KEY; do
  [ -n "$(setting $name)" ] || save $name "$(openssl rand -hex 24)"
done

# Before the start, so a site that runs is a site that is backed up. A night missed while the server was
# off is made up at the next start, when the database may need a few minutes: hence the retries.
units=${SYSTEMD_DIR:-/etc/systemd/system}
cat >"$units/panxg-backup.service" <<UNIT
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
cat >"$units/panxg-backup.timer" <<'UNIT'
[Unit]
Description=Backup of PANXG English every night
[Timer]
OnCalendar=*-*-* 02:30:00 Asia/Ho_Chi_Minh
Persistent=true
[Install]
WantedBy=timers.target
UNIT
# Off until the owner turns the timer on, and running this script again does not change that: HUONG_DAN.md.
# KillMode: a stop or the time limit must not reach a swap, only the script, which ends the rest itself.
# LogLevelMax: without it systemd writes three lines for every run that found nothing.
cat >"$units/panxg-auto-update.service" <<UNIT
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
cat >"$units/panxg-auto-update.timer" <<'UNIT'
[Unit]
Description=Update of PANXG English to the newest main, every 5 minutes
[Timer]
OnCalendar=*:0/5
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable -q --now panxg-backup.timer || die "chưa bật được sao lưu hằng đêm."

echo "Đang dựng và chạy. Lần đầu mất vài phút..."
not_built=
if ! compose build; then
  # Without the Internet the images of this very version may still be here. They are of this version unless
  # .good names another one: then an update lost its power during the build.
  docker image inspect panxg-migrate panxg-api panxg-web >/dev/null 2>&1 &&
    [ "$(cat .good 2>/dev/null || git rev-parse HEAD)" = "$(git rev-parse HEAD)" ] ||
    die "không dựng được. Xem lỗi ở trên, rồi chạy lại."
  not_built="KHÔNG dựng lại được, dùng bản đã dựng sẵn trên máy: $(git log -1 --format='%h, ngày %cs')"
  echo "CHÚ Ý: $not_built. Lỗi dựng ở ngay trên."
fi

# A site that is down hurts nobody by a restart, and its attempts stay open until it is back.
healthy() {
  [ -n "$old_domain" ] && curl -fsS -o /dev/null --max-time 20 --retry 2 --retry-delay 2 --retry-all-errors \
    --resolve "$old_domain:443:127.0.0.1" "https://$old_domain/api/health" 2>/dev/null
}
if healthy && open=$(open_attempts || echo "một số") && [ "$open" != 0 ]; then
  echo "Đang có $open Lượt làm chưa nộp, và trang có thể ngắt vài giây. Bài đã lưu không mất."
  read -rp "Gõ \"tiep tuc\" để làm ngay, Enter để dừng: " answer || true
  [ "$answer" = "tiep tuc" ] || die "chưa khởi động lại gì. Chạy lại khi không có ai thi."
fi

swap() {
  save SITE_ADDRESS "$SITE_ADDRESS"
  save PUBLIC_URL "$PUBLIC_URL"
  save GOOGLE_CLIENT_ID "$GOOGLE_CLIENT_ID"
  [ -z "$backup" ] || ./restore.sh "$backup" || die "chưa khôi phục được, xem lý do ở trên.
Lần chạy trước đã khôi phục xong rồi mới dừng ở bước khác thì chạy: deploy/setup.sh"
  start || die "chưa chạy được. Xem mục \"Khi trang không mở được\" trong HUONG_DAN.md."
  echo "Đang chờ chứng chỉ HTTPS, tối đa 3 phút..."
  curl -fsS -o /dev/null --max-time 20 --retry 30 --retry-delay 5 --retry-max-time 180 --retry-all-errors \
    "https://$domain/api/health" 2>/dev/null ||
    die "chưa có chứng chỉ HTTPS. Mở cổng 80 và 443 ở trang của nhà cung cấp máy chủ, rồi chạy lại."
  ./smoke.sh || die "trang đã chạy nhưng có mục KHÔNG ĐẠT ở trên."
  passed
  echo "XONG: https://$domain${not_built:+ ($not_built)}"
}
away swap
