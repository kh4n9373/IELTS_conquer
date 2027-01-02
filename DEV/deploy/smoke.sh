#!/usr/bin/env bash
# Checks a running copy and changes nothing in it: ./smoke.sh [https://address]
# On the machine that runs the containers it also looks inside them. Prints no secret and no code.
set -uo pipefail
cd "$(dirname "$0")"
compose() { COMPOSE_PROFILES=worker docker compose -f compose.yml "$@"; }

url=${1:-$(compose exec -T api printenv PUBLIC_URL 2>/dev/null)}
[ -n "$url" ] || { echo "Chưa có bản nào đang chạy ở máy này. Dùng: ./smoke.sh https://<địa chỉ>" >&2; exit 2; }
# Only a copy on this machine has a certificate that nobody else signed.
case $url in https://localhost | https://localhost:*) ask=(curl -sk) ;; *) ask=(curl -s) ;; esac
ask+=(--max-time 20)

failed=0
check() { # check <name> <expected> <got>
  if [ "$2" = "$3" ]; then echo "ĐẠT        $1"; else echo "KHÔNG ĐẠT  $1 (cần: $2, có: ${3:-không có gì})"; failed=1; fi
}
status() { "${ask[@]}" -o /dev/null -w '%{http_code}' "$@"; }

check "API và database khỏe" '{"status":"ok"} 200' "$("${ask[@]}" -w ' %{http_code}' "$url/api/health")"
check "Chat service khỏe" '{"status":"ok"} 200' "$("${ask[@]}" -w ' %{http_code}' "$url/api/class-chat/health")"
check "Địa chỉ API lạ trả JSON 404" '{"error":"not_found"} 404' "$("${ask[@]}" -w ' %{http_code}' "$url/api/khong-co")"
for page in / /login /join/ABCD2345 /tests/any/structure; do
  check "Mở thẳng $page ra trang web" 1 "$("${ask[@]}" "$url$page" | grep -c '<div id="root">')"
done
headers=$("${ask[@]}" -D - -o /dev/null "$url/" | tr -d '\r' | tr '[:upper:]' '[:lower:]')
for header in "strict-transport-security: max-age=31536000" "x-content-type-options: nosniff" \
  "x-frame-options: deny" "referrer-policy: strict-origin-when-cross-origin" "cache-control: no-cache"; do
  check "Header $header" 1 "$(grep -cx "$header" <<<"$headers")"
done
check "Mở file không chữ ký bị từ chối" 403 "$(status "$url/npa-files/tests/x.pdf")"
check "Liệt kê kho file bị từ chối" "403 403 403" \
  "$(status "$url/npa-files") $(status "$url/npa-files/") $(status "$url/npa-files/tests/?list-type=2")"
check "Ghi và xóa file qua web bị từ chối" "403 403" \
  "$(status -X PUT -d x "$url/npa-files/tests/x.pdf") $(status -X DELETE "$url/npa-files/tests/x.pdf")"

# On localhost some of these ports are open on purpose, for this machine only.
if [ "${ask[1]}" = -s ]; then
  host=${url#https://}
  check "http:// tự chuyển sang https://" "$url/login" "$("${ask[@]}" -o /dev/null -w '%{redirect_url}' "http://$host/login")"
  open=
  for port in 5432 9000 3000 3001 6379 15432 19000; do
    took=$(curl -s -o /dev/null --max-time 5 -w '%{time_connect}' "http://$host:$port/")
    [ "$took" = 0.000000 ] || open="${open:+$open }$port" # it connected, whatever came after
  done
  check "Cổng của database, kho file, Redis và API/Chat đóng" "không cổng nào mở" "${open:-không cổng nào mở}"
fi

if [ -n "$(compose ps -q api 2>/dev/null)" ]; then
  # Not a failed check: that would take back a good version, and the old one has no backup either.
  if type systemctl >/dev/null 2>&1 && ! systemctl is-active -q panxg-backup.timer; then
    echo "CHÚ Ý      Máy chủ chưa tự sao lưu hằng đêm. Chạy một lần: deploy/setup.sh"
  fi
  # Not failed checks either: the site works without a worker, and no older version helps when Gemini is down.
  if [ -n "$(compose ps -q --status running worker 2>/dev/null)" ]; then
    # Asked from inside the worker: another key, model or network can work where this one does not.
    { read -r model; read -r answer; } <<<"$(compose exec -T worker python - 2>/dev/null <<'PY'
import os
import signal
import httpx
from npa_api.shared.infrastructure.gemini import DEFAULT_MODEL, URL

signal.alarm(30)  # ends this program, also when the answer trickles in
model = os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
print(model, flush=True)
try:
    reply = httpx.post(
        URL.format(model=model),
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
        json={"contents": [{"role": "user", "parts": [{"text": "Reply with OK."}]}]},
        timeout=20,
    )
    print(f"HTTP {reply.status_code}")
except Exception as err:  # its text may hold the key
    print(type(err).__name__)
PY
)"
    case $answer in
      "HTTP 200") fix= ;;
      "HTTP 400" | "HTTP 401" | "HTTP 402" | "HTTP 403") fix="Khóa sai, bị khóa hoặc hết tiền. Xem khóa ở https://aistudio.google.com/apikey. Cần đổi khóa thì chạy deploy/setup.sh và dán khóa mới" ;;
      "HTTP 404") fix="Google không cho khóa này dùng model đó. Chọn model khác ở https://ai.google.dev/gemini-api/docs/models, ghi dòng GEMINI_MODEL=<tên model> trong deploy/.env, rồi chạy deploy/setup.sh" ;;
      "HTTP 429") fix="Khóa hết hạn mức. Chờ, hoặc nâng hạn mức ở https://aistudio.google.com" ;;
      *) fix="Google hoặc mạng của máy chủ có thể đang lỗi. Vài phút sau chạy lại deploy/smoke.sh" ;;
    esac
    [ -z "$fix" ] || echo "CHÚ Ý      Worker không dùng được Gemini nên chưa đọc được PDF: ${answer:-không trả lời}, model ${model:-không rõ}. $fix"
  # A copy on localhost is a trial or a drill.
  elif [ "${ask[1]}" = -s ]; then
    if compose exec -T api sh -c '[ -n "$GEMINI_API_KEY" ]' </dev/null; then
      echo "CHÚ Ý      Có GEMINI_API_KEY nhưng worker đọc PDF không chạy. Chạy deploy/setup.sh. Vẫn vậy thì xem: docker compose -f deploy/compose.yml logs --tail 50 worker"
    else
      echo "CHÚ Ý      Máy chủ chưa tự đọc PDF của giáo viên: thiếu GEMINI_API_KEY. Chạy deploy/setup.sh và dán khóa: mục 13 của HUONG_DAN.md"
    fi
  fi
  check "API nối bằng npa_app, không đọc được dòng nào khi chưa có danh tính" "ok" "$(compose exec -T api python - <<'PY' 2>&1 | tail -1
import os
import sys
import psycopg

# The text of an error may hold the address with its password.
sys.excepthook = lambda kind, *_: print(kind.__name__)
with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
    who = conn.execute(
        "select rolname, rolsuper, rolbypassrls from pg_roles where rolname = session_user"
    ).fetchone()
    tables = conn.execute(
        """select format('%I.%I', schemaname, tablename) from pg_tables
           where schemaname not in ('pg_catalog', 'information_schema')"""
    ).fetchall()
    seen = []
    for role in ("npa_app", "npa_student", "npa_teacher"):
        conn.execute(f"set role {role}")
        for (table,) in tables:
            try:
                if conn.execute(f"select 1 from {table} limit 1").fetchone():
                    seen.append(f"{role} {table}")
            except psycopg.errors.InsufficientPrivilege:
                pass
print("ok" if who == ("npa_app", False, False) and tables and not seen else f"{who} {seen}")
PY
)"
  # Only the names of the settings that are there: a failed check prints what it got.
  check "Redis phản hồi PONG" "PONG" "$(compose exec -T redis redis-cli ping 2>/dev/null | tr -d '\r')"
  check "API chạy production và không có mật khẩu của owner" "production, mật khẩu: không có" \
    "$(compose exec -T api sh -c 'found=${DATABASE_OWNER_URL:+DATABASE_OWNER_URL }${POSTGRES_PASSWORD:+POSTGRES_PASSWORD}
      echo "$APP_ENV, mật khẩu: ${found:-không có}"')"

  code=SMQKE$(printf '%03d' $((RANDOM % 1000)) | tr 01 23)
  status "$url/api/invites/$code" >/dev/null
  status -H "Referer: $url/join/$code" "$url/join/$code" >/dev/null
  logs=$(compose logs --no-color 2>&1)
  check "Log không có mã mời vừa thử" 0 "$(grep -c "$code" <<<"$logs")"
  check "Log không có link PDF đã ký, link mật khẩu, dòng dữ liệu bị lỗi" 0 \
    "$(grep -ciE 'x-amz-|[?&]token=|failing row' <<<"$logs")"
else
  echo "BỎ QUA     Phần bên trong container: bản này không chạy ở máy này"
fi
exit $failed
