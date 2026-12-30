#!/usr/bin/env bash
# Creates an admin account. The password is typed hidden and stays out of the shell history.
set -euo pipefail
cd "$(dirname "$0")"

read -rp "Email của admin: " ADMIN_EMAIL
IFS= read -rsp "Mật khẩu, từ 12 ký tự (gõ không hiện gì): " ADMIN_PASSWORD; echo
IFS= read -rsp "Gõ lại mật khẩu: " again; echo
[ "$ADMIN_PASSWORD" = "$again" ] || { echo "Chưa tạo admin: hai lần gõ không giống nhau." >&2; exit 1; }
export ADMIN_EMAIL ADMIN_PASSWORD
docker compose --progress quiet -f compose.yml run --rm -T -e ADMIN_EMAIL -e ADMIN_PASSWORD migrate npa-create-admin </dev/null
