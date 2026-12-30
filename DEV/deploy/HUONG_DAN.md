# Cài và chạy PANXG English trên máy chủ

Làm lần lượt từ mục 1. Mỗi khối lệnh ghi rõ gõ ở **máy Mac** (ứng dụng Terminal) hay ở **máy chủ**.

> **Không dán mật khẩu, khóa SSH, link đặt mật khẩu hay nội dung file `deploy/.env` vào chat với bất kỳ ai, kể cả AI.** Khi nhờ giúp, chỉ gửi dòng báo lỗi, và đọc lại trước khi gửi.

Chữ viết hoa trong lệnh là chỗ bạn thay: `IP` là địa chỉ máy chủ (ví dụ `203.0.113.7`), `TEN-MIEN` là tên miền (ví dụ `thi.example.com`).

## 1. Thuê máy chủ

Cần:

- **Ubuntu 24.04**, mới tinh, không cài kèm gì (không chọn "WordPress", "cPanel"…).
- Từ **2 CPU, 4 GB RAM, 40 GB ổ đĩa**, có một địa chỉ **IPv4** riêng.
- Nếu trang của nhà cung cấp có tường lửa riêng ("Firewall", "Security Group"): mở cổng **22, 80, 443** (TCP), ngoài ra không mở gì.

Thuê xong, bạn nhận được địa chỉ IP và mật khẩu của `root`.

## 2. Trỏ tên miền

Ở nơi quản lý tên miền, vào phần DNS:

- Tạo **một** bản ghi loại **A**, giá trị là IP của máy chủ.
- **Không tạo bản ghi AAAA** (IPv6). Có sẵn thì xóa: với IPv6, máy chủ không phân biệt được từng người, và cả lớp sẽ dùng chung một hạn mức đăng nhập.
- Dùng Cloudflare thì tắt đám mây cam (chọn "DNS only").

Chờ khoảng 10 phút.

## 3. Đăng nhập bằng khóa SSH

Khóa SSH thay cho mật khẩu của máy chủ. Gõ từng lệnh **ở máy Mac**.

Nhà cung cấp cho tên khác `root` (ví dụ `ubuntu`) thì thay tên đó vào mọi chỗ có `root@IP`, và mỗi lần vào máy chủ, gõ `sudo -i` trước mọi lệnh khác.

Vào máy chủ một lần bằng mật khẩu. Nó bắt đổi mật khẩu thì đổi. Rồi gõ `exit` để về Mac:

```bash
ssh root@IP
```

Tạo khóa. Đã có khóa thì lệnh không tạo lại. Nên đặt một mật khẩu cho khóa:

```bash
ls ~/.ssh/id_ed25519.pub || ssh-keygen -t ed25519
```

Chép khóa lên máy chủ, gõ mật khẩu của `root` lần cuối:

```bash
ssh-copy-id -i ~/.ssh/id_ed25519.pub root@IP
```

Vào lại. Lần này phải vào được mà không hỏi mật khẩu của `root`:

```bash
ssh -o PasswordAuthentication=no root@IP
```

> **Bước dưới tắt mật khẩu cho mọi tài khoản trên máy.** Có người khác đang vào máy này bằng mật khẩu thì bỏ qua, sang mục 4: làm là họ bị khóa ngoài.

Đã vào được bằng khóa thì tắt đăng nhập bằng mật khẩu, theo đúng thứ tự:

1. **Giữ nguyên cửa sổ đang vào máy chủ.** Đừng đóng cho tới hết bước 3.
2. Trong cửa sổ đó, **ở máy chủ:**

   ```bash
   printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' > /etc/ssh/sshd_config.d/00-panxg.conf
   sshd -t && systemctl restart ssh
   ```

3. Mở **cửa sổ Terminal thứ hai** trên Mac, gõ `ssh root@IP`. Vào được thì gõ `exit`, rồi thử `ssh -o PubkeyAuthentication=no root@IP`: phải báo `Permission denied` mà không hỏi mật khẩu. **Không vào được bằng khóa** thì quay lại cửa sổ thứ nhất, gõ lệnh dưới **ở máy chủ**, rồi làm lại mục này:

   ```bash
   rm /etc/ssh/sshd_config.d/00-panxg.conf && systemctl restart ssh
   ```

Lỡ bị khóa ngoài: trang của nhà cung cấp có nút mở màn hình máy chủ ("Console", "VNC"), vào đó và gõ lệnh ở bước 3.

## 4. Cài

**Ở máy chủ:**

```bash
apt update && apt install -y git
git clone https://github.com/kh4n9373/IELTS_conquer.git /opt/panxg
cd /opt/panxg/DEV
deploy/setup.sh
```

Lệnh hỏi:

- **Tên miền.**
- **Google Client ID.** Chưa có thì bấm Enter, thêm sau ở mục 6.
- Có cài Docker không: bấm Enter.
- **Có bật tường lửa không** (chỉ hỏi lần đầu, khi tường lửa của máy đang tắt). Máy chỉ chạy PANXG thì gõ `bat`. Máy còn chạy thứ khác, hoặc không chắc, thì bấm Enter: trang vẫn chạy. Luật tường lửa có sẵn không bị đổi; luật nào chặn cổng 80 hay 443 thì lệnh dừng và nêu ra.

Lệnh tự tạo mọi mật khẩu, tự cập nhật bảo mật và đồng bộ giờ. Lần đầu mất vài phút. Chạy xong, dòng cuối là `XONG: https://TEN-MIEN`. Gặp dòng `DỪNG:` thì làm theo dòng đó rồi chạy lại; chạy lại bao nhiêu lần cũng không đổi mật khẩu và không mất dữ liệu.

Mất kết nối giữa chừng, ở lệnh này cũng như `update.sh` và `rollback.sh`: vào lại máy chủ, gõ `cat /opt/panxg/DEV/deploy/last-run.log`. Dòng đầu ghi lệnh nào, chạy lúc nào. Có `XONG` hoặc `DỪNG:` ở cuối là đã chạy hết; chưa có thì chờ vài phút rồi xem lại. Không có file, hoặc file là của lần trước, thì lệnh đã dừng trước khi thay bản: chạy lại lệnh.

- **Không sửa bốn mật khẩu trong `deploy/.env`.** Sửa là trang không mở được dữ liệu cũ. Cũng không xóa file này.
- **Để trống** `GEMINI_API_KEY`, `GROQ_API_KEY`, `AI_EXPLANATIONS`, `AI_CHAT`, `AI_REVIEW_CHAT`. Bản đầu không bật AI trên máy chủ.

Từ mục này trở đi, mỗi lần vào lại máy chủ, gõ `cd /opt/panxg/DEV` trước.

Kiểm thêm một lần từ ngoài. Trên một máy Mac có sẵn code, **trong thư mục `DEV`:** `deploy/smoke.sh https://TEN-MIEN`. Mọi dòng phải là `ĐẠT`; dòng cuối `BỎ QUA` là bình thường.

## 5. Tạo tài khoản admin

**Ở máy chủ:**

```bash
deploy/create-admin.sh
```

Gõ email rồi gõ mật khẩu hai lần, từ 12 ký tự. Mật khẩu không hiện khi gõ. Sau đó vào `https://TEN-MIEN/login` để thử.

## 6. Bật đăng nhập Google

**Rất nên bật**, vì máy chủ chưa gửi được email:

- Giáo viên do admin tạo không nhận được email đặt mật khẩu. Họ vào thẳng bằng Google, nếu email đó là tài khoản Google. Không có Google thì mỗi người cần bạn gửi một link ở mục 7.
- "Quên mật khẩu" trên trang không dùng được. Người có Google thì vẫn vào lại được.

Làm ở [Google Cloud Console](https://console.cloud.google.com/), bằng tài khoản Google của bạn:

1. Tạo một project mới.
2. Vào **Google Auth Platform** (hoặc "OAuth consent screen"), điền tên ứng dụng và email. Chọn đối tượng **External**.
3. Ở phần **Audience**, bấm **Publish app** để trạng thái là **In production**. Còn "Testing" thì chỉ người trong danh sách thử mới vào được.
4. Vào **Clients**, tạo client loại **Web application**. Ở **Authorized JavaScript origins**, thêm đúng `https://TEN-MIEN`, không có dấu `/` ở cuối.
5. Chép **Client ID** (kết thúc bằng `.apps.googleusercontent.com`). Không cần Client secret.
6. **Ở máy chủ**, lúc không có ai thi (trang ngắt vài giây), chạy lại `deploy/setup.sh`: Enter để giữ tên miền, rồi dán Client ID.

Google có thể cần vài phút tới vài giờ mới nhận. Thử bằng một tài khoản Google khác với tài khoản đã tạo project.

## 7. Có người không vào được

Lệnh này in một link đặt mật khẩu cho người đã có tài khoản (học viên, giáo viên hoặc admin). **Ở máy chủ:**

```bash
docker compose -f deploy/compose.yml exec api npa-password-link hocvien@example.com
```

- **Ai cầm link cũng đặt được mật khẩu của người đó.** Chỉ gửi riêng cho đúng người, không gửi vào nhóm, không dán vào chat với AI.
- Link dùng một lần, hết hạn sau 1 giờ. Link mới làm link cũ hết dùng được, nên chạy lệnh một lần rồi chờ, không chạy nhiều lệnh cùng lúc.
- Gõ đúng lệnh trên, giữ nguyên chữ `exec`. Cách khác có thể để link nằm lại trong log.

## 8. Cập nhật bản mới

Làm khi không có ai thi. **Ở máy chủ:**

```bash
cd /opt/panxg/DEV
deploy/update.sh
```

- Lệnh lấy bản mới nhất đã đạt kiểm tra tự động trên GitHub, dựng xong rồi mới thay. Trong lúc dựng, trang vẫn chạy; lúc thay, trang ngắt trong chốc lát.
- Đang có học viên làm bài thì lệnh dừng và nêu số Lượt làm. Chờ họ nộp. Chỉ khi thật gấp mới dùng `deploy/update.sh --force`.
- Dòng cuối là `XONG` thì mở trang xem lại. `DỪNG:` thì dòng đó nói trang đang chạy bản nào và làm gì tiếp.

Mỗi tháng một lần, lúc không có ai thi, gõ `reboot` để nhận các bản vá của Ubuntu. Trang tự lên lại sau một hai phút.

## 9. Quay lại bản trước

**Ở máy chủ:**

```bash
deploy/rollback.sh
```

- Chỉ quay lại được **một** bản, là bản chạy tốt gần nhất trước bản đang dùng. Dữ liệu giữ nguyên.
- Lệnh báo bản mới đã thay đổi database: nếu không chắc thì bấm Enter để dừng, và hỏi người làm code trước.
- Quay lại rồi thì đừng chạy `update.sh` cho tới khi lỗi được sửa.

## 10. Xem log

**Ở máy chủ:**

```bash
docker compose -f deploy/compose.yml ps -a                  # phần nào đang chạy
docker compose -f deploy/compose.yml logs --tail 100 api    # thay api bằng web, db, minio, migrate, check-settings
```

Trước khi gửi log cho người khác, đọc lại xem có tên hay email của học viên không.

## 11. Khi trang không mở được

Làm lần lượt, tới khi trang chạy lại:

1. Thử bằng 4G trên điện thoại. Mở được thì lỗi ở mạng của bạn.
2. Không vào được cả `ssh root@IP`: máy chủ đang tắt hoặc hỏng. Bật lại ở trang của nhà cung cấp.
3. Vào được máy chủ thì gõ:

   ```bash
   cd /opt/panxg/DEV
   df -h /            # cột Use% là 100% thì ổ đĩa đầy: xem dưới
   deploy/setup.sh    # Enter hai lần. Tự kiểm tên miền, cổng, chứng chỉ rồi chạy lại mọi phần
   ```

4. `setup.sh` báo `DỪNG:` thì làm theo. Nó dừng ở phần nào chưa chạy được thì xem log của phần đó (mục 10): `check-settings` là sai cài đặt, `migrate` là lỗi database, `web` là lỗi chứng chỉ hoặc tên miền.
   Trang đang hỏng thì lệnh bật lại ngay, kể cả khi có Lượt làm chưa nộp. Trang vẫn khỏe mà có người đang thi thì lệnh hỏi trước: bấm Enter để không khởi động lại gì, gõ `tiep tuc` nếu vẫn cần (ví dụ trang mở được mà PDF không hiện).
   `XONG` có kèm `KHÔNG dựng lại được`: trang đã chạy bằng bản dựng sẵn, thường do mất mạng tới Docker Hub. Không cần làm gì thêm.
5. Trang hỏng ngay sau khi cập nhật thì chạy `deploy/rollback.sh`.

Ổ đĩa đầy: `docker builder prune -af` xóa phần dựng tạm, không đụng dữ liệu. Lần chạy `setup.sh` sau đó làm trang ngắt vài giây.

**Không bao giờ gõ** `docker compose … down -v`, `docker volume rm` hay `docker volume prune`: các lệnh đó xóa toàn bộ bài làm và file đề. Ở bản này chưa có sao lưu tự động (#275).
