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
- **Địa chỉ Gmail để gửi link đặt mật khẩu.** Chưa có thì bấm Enter, thêm sau ở mục 6.
- **Khóa Gemini để máy chủ tự đọc PDF.** Chưa có thì bấm Enter, thêm sau ở mục 13.
- Có cài Docker không: bấm Enter.
- **Có bật tường lửa không** (chỉ hỏi lần đầu, khi tường lửa của máy đang tắt). Máy chỉ chạy PANXG thì gõ `bat`. Máy còn chạy thứ khác, hoặc không chắc, thì bấm Enter: trang vẫn chạy. Luật tường lửa có sẵn không bị đổi; luật nào chặn cổng 80 hay 443 thì lệnh dừng và nêu ra.

Lệnh tự tạo mọi mật khẩu, tự cập nhật bảo mật và đồng bộ giờ. Lần đầu mất vài phút. Chạy xong, dòng cuối là `XONG: https://TEN-MIEN`. Gặp dòng `DỪNG:` thì làm theo dòng đó rồi chạy lại; chạy lại bao nhiêu lần cũng không đổi mật khẩu và không mất dữ liệu.

Mất kết nối giữa chừng, ở lệnh này cũng như `update.sh` và `rollback.sh`: vào lại máy chủ, gõ `cat /opt/panxg/DEV/deploy/last-run.log`. Dòng đầu ghi lệnh nào, chạy lúc nào. Có `XONG` hoặc `DỪNG:` ở cuối là đã chạy hết; chưa có thì chờ vài phút rồi xem lại. Không có file, hoặc file là của lần trước, thì lệnh đã dừng trước khi thay bản: chạy lại lệnh.

- **Không tự sửa bốn mật khẩu trong `deploy/.env`.** Sửa là trang không mở được dữ liệu cũ. Cũng không xóa file này. Cần đổi vì bị lộ thì có lệnh ở mục 14.
- **Để trống** `GROQ_API_KEY`, `AI_EXPLANATIONS`, `AI_CHAT`, `AI_REVIEW_CHAT`. Bản đầu không bật Lời giải thích và Chatbot. Có khóa Gemini thì máy chủ chỉ dùng nó để tách câu hỏi từ PDF (mục 13).

Từ mục này trở đi, mỗi lần vào lại máy chủ, gõ `cd /opt/panxg/DEV` trước.

Từ lúc này máy chủ tự sao lưu mỗi đêm. Làm ngay **mục 12** để có bản sao lưu ngoài máy chủ và thử khôi phục: **chưa có dòng `ĐẠT` của lần diễn tập thì chưa mở cho học viên.**

Kiểm thêm một lần từ ngoài. Trên một máy Mac có sẵn code, **trong thư mục `DEV`:** `deploy/smoke.sh https://TEN-MIEN`. Mọi dòng phải là `ĐẠT`; dòng cuối `BỎ QUA` là bình thường.

## 5. Tạo tài khoản admin

**Ở máy chủ:**

```bash
deploy/create-admin.sh
```

Gõ email rồi gõ mật khẩu hai lần, từ 12 ký tự. Mật khẩu không hiện khi gõ. Sau đó vào `https://TEN-MIEN/login` để thử.

## 6. Bật gửi email và đăng nhập Google

Hai phần độc lập, **rất nên bật cả hai**. Chưa bật gửi email thì:

- Giáo viên do admin tạo không nhận được email đặt mật khẩu, và "Quên mật khẩu" trên trang báo chưa gửi được email.
- Họ chỉ vào được bằng Google, nếu phần đó đã bật và email đó là tài khoản Google. Không thì mỗi người cần bạn gửi một link ở mục 7.

### Gửi email bằng Gmail

Nên tạo một Gmail riêng cho việc này: người nhận thấy địa chỉ đó, và ai đọc được file `deploy/.env` là đọc và gửi được thư của Gmail đó.

1. Đăng nhập Gmail đó, mở [Bảo mật của tài khoản Google](https://myaccount.google.com/security) và bật **Xác minh 2 bước**. Chưa bật thì Google không cho làm bước 2.
2. Mở [Mật khẩu ứng dụng](https://myaccount.google.com/apppasswords), gõ tên bất kỳ (ví dụ `PANXG`), bấm **Tạo**. Google hiện **16 chữ cái**, chia bốn nhóm. Đây không phải mật khẩu đăng nhập Gmail. Để nguyên cửa sổ đó, vì Google chỉ hiện một lần.
3. **Ở máy chủ**, lúc không có ai thi (trang ngắt vài giây):

   ```bash
   cd /opt/panxg/DEV
   deploy/setup.sh
   ```

   Enter hai lần để giữ tên miền và Google Client ID. Gõ địa chỉ Gmail, Enter. Dán 16 chữ cái, Enter: **màn hình không hiện gì là đúng**, dán cả khoảng trắng cũng được. Câu hỏi khóa Gemini thì bấm Enter. Chờ tới dòng `XONG`.
4. Gửi một thư thử. **Ở máy chủ**, thay bằng một địa chỉ email khác của bạn:

   ```bash
   docker compose -f deploy/compose.yml exec api npa-test-mail ban@example.com
   ```

   `Đã gửi` thì mở hộp thư đó xem. Rồi thử "Quên mật khẩu" trên trang bằng tài khoản của bạn. Bấm **Không phải thư rác** nếu thư nằm trong mục Thư rác, và dặn người dùng xem mục đó.

Khi thư không tới:

- Lệnh thử báo **không nhận địa chỉ hoặc mật khẩu ứng dụng**: mật khẩu đã bị xóa, hoặc bạn vừa đổi mật khẩu Gmail (đổi là mọi mật khẩu ứng dụng mất hiệu lực). Làm lại từ bước 2, gõ lại địa chỉ Gmail khi `setup.sh` hỏi.
- Lệnh thử báo **tạm từ chối đăng nhập**: chờ một giờ rồi thử lại. Chưa cần tạo mật khẩu ứng dụng mới.
- Lệnh thử báo **không nối được** hoặc **không trả lời**: nhà cung cấp máy chủ có thể chặn cổng gửi mail. Nhắn họ mở **cổng 587 chiều đi (TCP)**.
- Lệnh thử báo **từ chối**: thường là hết số thư của ngày. Gmail thường gửi được khoảng **500 thư mỗi ngày**, Google Workspace khoảng 2.000. Quá số đó Gmail ngừng gửi tới 24 giờ rồi tự chạy lại.
- Lệnh thử báo `Đã gửi` mà không thấy: xem mục Thư rác, và xem hộp thư của Gmail gửi có thư báo trả lại không.
- "Quên mật khẩu" **luôn trả lời giống nhau**, dù email có tài khoản hay không và thư có gửi được hay không, để người lạ không dò được ai có tài khoản. Muốn biết có lỗi không: `docker compose -f deploy/compose.yml logs --since 24h api | grep -E -A1 "Could not send|Too many password links|Stopped before|No more password links"`.
  - `Could not send`: thư gửi lỗi. Chạy lệnh thử ở bước 4 để biết vì sao.
  - `Too many password links`: quá nhiều yêu cầu cùng lúc, trang tạm báo chưa gửi được email.
  - `Stopped before`: máy chủ khởi động lại khi thư chưa gửi xong. Người dùng bấm lại là được.
  - `No more password links`: đã hết số thư của "Quên mật khẩu" cho tới giờ ghi ở dòng đó (giờ UTC, cộng 7 ra giờ Việt Nam).
- "Quên mật khẩu" gửi cho mỗi tài khoản **một thư mỗi giờ**, và cho tất cả tối đa **40 thư trong 6 giờ**. Nhờ vậy người lạ không làm đầy hộp thư của ai, không làm hỏng link vừa gửi, và không dùng hết số thư của Gmail: tài khoản giáo viên bạn tạo vẫn nhận được thư. Ai cần link ngay thì dùng mục 7.
- Trong lúc chờ sửa, dùng link ở mục 7.

Muốn tắt gửi email: `sed -i '/^SMTP_/d' deploy/.env` rồi chạy `deploy/setup.sh`, Enter ở mọi câu hỏi. Rồi xóa mật khẩu ứng dụng ở trang của bước 2.

### Đăng nhập bằng Google

Làm ở [Google Cloud Console](https://console.cloud.google.com/), bằng tài khoản Google của bạn:

1. Tạo một project mới.
2. Vào **Google Auth Platform** (hoặc "OAuth consent screen"), điền tên ứng dụng và email. Chọn đối tượng **External**.
3. Ở phần **Audience**, bấm **Publish app** để trạng thái là **In production**. Còn "Testing" thì chỉ người trong danh sách thử mới vào được.
4. Vào **Clients**, tạo client loại **Web application**. Ở **Authorized JavaScript origins**, thêm đúng `https://TEN-MIEN`, không có dấu `/` ở cuối.
5. Chép **Client ID** (kết thúc bằng `.apps.googleusercontent.com`). Không cần Client secret.
6. **Ở máy chủ**, lúc không có ai thi (trang ngắt vài giây), chạy lại `deploy/setup.sh`: Enter để giữ tên miền, dán Client ID, rồi Enter ở các câu sau để giữ nguyên.

Google có thể cần vài phút tới vài giờ mới nhận. Thử bằng một tài khoản Google khác với tài khoản đã tạo project.

## 7. Có người không vào được

Bảo họ thử "Quên mật khẩu" trước, nếu đã bật gửi email (mục 6). Vẫn không được, hoặc chưa bật, thì lệnh này in một link đặt mật khẩu cho người đã có tài khoản (học viên, giáo viên hoặc admin). **Ở máy chủ:**

```bash
docker compose -f deploy/compose.yml exec api npa-password-link hocvien@example.com
```

- **Ai cầm link cũng đặt được mật khẩu của người đó.** Chỉ gửi riêng cho đúng người, không gửi vào nhóm, không dán vào chat với AI.
- Link dùng một lần, hết hạn sau 1 giờ. Link mới làm link cũ hết dùng được, nên chạy lệnh một lần rồi chờ, không chạy nhiều lệnh cùng lúc.
- Gõ đúng lệnh trên, giữ nguyên chữ `exec`. Cách khác có thể để link nằm lại trong log.

## 8. Cập nhật bản mới

Có hai cách: máy chủ tự làm sau mỗi lần merge, hoặc bạn gõ lệnh. Lúc mới cài, tự cập nhật đang **tắt**.

### Tự cập nhật sau khi merge

**Ở máy chủ:**

```bash
systemctl enable --now panxg-auto-update.timer     # bật
systemctl disable --now panxg-auto-update.timer    # tắt; đang cập nhật dở thì lần đó vẫn chạy nốt
deploy/auto-update.sh --status                     # bật hay tắt, bản nào đang chạy, lần gần nhất, sao lưu
```

Bật hay tắt rồi thì giữ nguyên, kể cả khi chạy lại `setup.sh` hay khởi động lại máy. Báo `Unit file … does not exist` thì chạy `deploy/setup.sh` một lần rồi bật lại.

Bật rồi thì sau khi bạn merge vào `main`:

1. Cứ 5 phút máy chủ hỏi GitHub một lần xem có bản mới không. Không có thì không làm gì.
2. Có bản mới thì chờ GitHub kiểm tra xong. Không đạt thì không lấy.
3. Đang có người thi thì chờ tới khi họ nộp hết. Tự cập nhật không bao giờ chen ngang.
4. Dựng bản mới, sao lưu, rồi mới thay. Lúc thay, trang ngắt trong chốc lát. Thường xong trong khoảng 10 phút sau khi GitHub kiểm tra xong.
5. Bản mới hỏng thì máy chủ tự quay lại bản trước và không thử lại bản hỏng đó. Bạn sửa rồi merge tiếp thì nó lấy bản mới hơn.

Cần biết:

- **Máy chủ không nhắn cho bạn khi có lỗi.** Sau mỗi lần merge, xem `deploy/auto-update.sh --status`. Chi tiết của lần gần nhất: `cat deploy/.auto/log`. Các lần trước: `journalctl -u panxg-auto-update -o cat`.
- Dựng hoặc sao lưu lỗi thì trang không bị đụng tới, và máy chủ thử lại sau 3 giờ. Không muốn chờ, hoặc muốn thử lại một bản đã bị bỏ, thì gõ `deploy/update.sh`.
- Bạn tự chạy `deploy/rollback.sh` thì bản vừa bỏ không quay lại, nhưng **bản merge sau đó thì có**. Muốn đứng yên ở bản cũ thì tắt tự cập nhật trước.
- Bạn gõ lệnh khác đúng lúc máy chủ đang tự cập nhật thì lệnh báo `đang có lệnh khác chạy`. Chờ vài phút rồi gõ lại.

### Tự cập nhật bị dừng

`--status` có dòng **Tự cập nhật ĐANG DỪNG**: máy chủ chờ bạn, và không tự làm gì nữa. (Cũng có dòng **Đang có lệnh khác chạy** thì chờ vài phút rồi xem lại.) Thử mở trang, rồi xem lý do ở cuối `deploy/.auto/log`:

- **Bản hỏng đã thay đổi database.** Quay lại có thể làm bản cũ hỏng, nên phải có người quyết định. Hỏi người làm code, rồi chọn một: `deploy/rollback.sh` (mục 9), hoặc merge bản sửa rồi gõ `deploy/update.sh` (bản hỏng đang chạy thì máy chủ không tự lấy bản sửa).
- **Lý do khác:** chạy `deploy/setup.sh`, rồi theo mục 11.

Lệnh bạn gõ báo `XONG` là tự cập nhật chạy tiếp, không cần bật lại.

### Tự gõ lệnh

Làm khi không có ai thi. **Ở máy chủ:**

```bash
cd /opt/panxg/DEV
deploy/update.sh
```

- Lệnh lấy bản mới nhất đã đạt kiểm tra tự động trên GitHub, dựng xong rồi mới thay. Trong lúc dựng, trang vẫn chạy; lúc thay, trang ngắt trong chốc lát.
- Trước khi thay, lệnh sao lưu một bản. Sao lưu lỗi thì lệnh dừng và không cập nhật.
- Đang có học viên làm bài thì lệnh dừng và nêu số Lượt làm. Chờ họ nộp. Chỉ khi thật gấp mới dùng `deploy/update.sh --force`.
- Dòng cuối là `XONG` thì mở trang xem lại. `DỪNG:` thì dòng đó nói trang đang chạy bản nào và làm gì tiếp.

> **Máy chủ cài từ trước khi có sao lưu** (gõ `systemctl list-timers panxg-backup.timer` thấy `0 timers listed`): sau lần `deploy/update.sh` đầu tiên, chạy `deploy/setup.sh` **một lần** (Enter ở mọi câu hỏi), rồi `deploy/backup.sh`, rồi làm mục 12. Lần cập nhật đó chạy bằng lệnh cũ, nên báo `XONG` mà **chưa có sao lưu nào**. Từ đó về sau `update.sh` tự cài và cập nhật lịch, cả lịch của tự cập nhật.

Lệnh báo `ổ đĩa sắp đầy` thì xem cuối mục 11.

Mỗi tháng một lần, lúc không có ai thi, gõ `reboot` để nhận các bản vá của Ubuntu. Trang tự lên lại sau một hai phút.

## 9. Quay lại bản trước

**Ở máy chủ:**

```bash
deploy/rollback.sh
```

- Quay về một bản chưa có sao lưu hay tự cập nhật thì phần đó không chạy nữa, dù lịch vẫn bật. Lệnh báo `CHÚ Ý`; lên lại bản mới là chạy tiếp.
- Chỉ quay lại được **một** bản, là bản chạy tốt gần nhất trước bản đang dùng. Dữ liệu giữ nguyên.
- Lệnh báo bản mới đã thay đổi database: nếu không chắc thì bấm Enter để dừng, và hỏi người làm code trước.
- Quay lại rồi thì đừng chạy `update.sh` cho tới khi lỗi được sửa. Tự cập nhật (nếu đang bật) không lấy lại bản vừa bỏ, chỉ lấy bản merge sau đó.

## 10. Xem log

**Ở máy chủ:**

```bash
docker compose -f deploy/compose.yml ps -a                  # phần nào đang chạy
docker compose -f deploy/compose.yml logs --tail 100 api    # thay api bằng web, worker, db, minio, migrate, check-settings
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
   deploy/setup.sh    # Enter ở mọi câu hỏi. Tự kiểm tên miền, cổng, chứng chỉ rồi chạy lại mọi phần
   ```

4. `setup.sh` báo `DỪNG:` thì làm theo. Nó dừng ở phần nào chưa chạy được thì xem log của phần đó (mục 10): `check-settings` là sai cài đặt, `migrate` là lỗi database, `api` có dòng `Mail settings missing` hoặc `SMTP_…` là cài đặt email trong `deploy/.env` bị thiếu hay sai (chạy lại `setup.sh` và gõ lại địa chỉ Gmail), `web` là lỗi chứng chỉ hoặc tên miền.
   Trang đang hỏng thì lệnh bật lại ngay, kể cả khi có Lượt làm chưa nộp. Trang vẫn khỏe mà có người đang thi thì lệnh hỏi trước: bấm Enter để không khởi động lại gì, gõ `tiep tuc` nếu vẫn cần (ví dụ trang mở được mà PDF không hiện).
   `XONG` có kèm `KHÔNG dựng lại được`: trang đã chạy bằng bản dựng sẵn, thường do mất mạng tới Docker Hub. Không cần làm gì thêm.
5. Trang hỏng ngay sau khi cập nhật thì chạy `deploy/rollback.sh`.

Ổ đĩa đầy: `docker builder prune -af` xóa phần dựng tạm, không đụng dữ liệu. Lần chạy `setup.sh` sau đó làm trang ngắt vài giây.

**Không bao giờ gõ** `docker compose … down -v`, `docker volume rm` hay `docker volume prune`: các lệnh đó xóa toàn bộ bài làm và file đề. Bản sao lưu gần nhất có thể cũ tới một ngày, nên bài làm sau đó sẽ mất hẳn.

## 12. Sao lưu và khôi phục

Mỗi đêm lúc **2 giờ 30** (giờ Việt Nam), máy chủ chép database, quyền truy cập và mọi file đề, file đáp án vào `/var/backups/panxg`. Học viên vẫn làm bài bình thường lúc đó. Máy chủ tắt đúng giờ đó thì chép bù khi bật lại. Máy chủ giữ 14 bản mới nhất (tính cả bản mà `update.sh` tạo).

> **Bản sao lưu có tên, email, bài làm của học viên và đáp án.** Không gửi cho ai, không để vào Google Drive, iCloud hay thư mục code. Mật khẩu của máy chủ (`deploy/.env`) không nằm trong đó.

### Sao lưu có đang chạy không?

**Ở máy chủ:**

```bash
systemctl list-timers panxg-backup.timer          # cột NEXT là lần chạy tới
ls /var/backups/panxg                             # tên là ngày giờ UTC, chậm hơn Việt Nam 7 tiếng
journalctl -u panxg-backup -n 20 -o cat           # có dòng XONG là tốt; DỪNG thì dòng đó nói lý do
deploy/backup.sh                                  # sao lưu ngay một bản
```

Bản lỗi không được tính và không xóa bản tốt nào. Mỗi lần chạy tối đa 20 phút; lỗi thì máy chủ tự thử lại sau 5 phút, tối đa 6 lần. `setup.sh`, `update.sh`, `rollback.sh` bị từ chối vì đang sao lưu thì chờ, hoặc dừng nó bằng `systemctl stop panxg-backup`. Kho file bị treo thì gõ `docker compose -f deploy/compose.yml restart minio`. Máy chủ không báo được cho bạn khi lỗi: **máy Mac là nơi báo**, nên cần làm bước dưới.

### Kéo về máy Mac

Máy chủ hỏng thì bản sao lưu nằm trên đó cũng mất, nên cần một bản ở Mac. **Ở máy Mac, trong thư mục `DEV` của code** (đăng nhập bằng khóa SSH như mục 3):

```bash
deploy/pull-backup.sh --install root@IP
```

Lệnh kéo ngay một bản về `~/PANXG-backup`, kiểm từng file, rồi cài lịch tự chạy mỗi ngày lúc 9 giờ sáng và mỗi lần bạn đăng nhập vào Mac. Kéo thêm lúc khác: `deploy/pull-backup.sh root@IP`.

- Dòng cuối phải là `XONG`. Lần chạy hằng ngày bị lỗi, hoặc bản trên máy chủ cũ hơn 26 giờ, thì Mac hiện một cửa sổ báo. Đọc lý do trong `~/Library/PANXG/pull-backup.log`.
- Khóa SSH có mật khẩu thì gõ một lần `ssh-add --apple-use-keychain ~/.ssh/id_ed25519`, và thêm vào file `~/.ssh/config` ba dòng `Host *`, `  AddKeysToAgent yes`, `  UseKeychain yes`. Không làm thì lịch hằng ngày không vào được máy chủ.
- **Bật FileVault** (System Settings > Privacy & Security). Mất máy Mac mà chưa bật là lộ dữ liệu học viên.
- File đã có ở Mac không bao giờ bị ghi đè. Lệnh báo **có file ở máy chủ khác file ở Mac** thì đừng xóa gì ở Mac, và tìm xem bên nào hỏng: chạy `deploy/restore-drill.sh ~/PANXG-backup/NGAY-GIO`, với `NGAY-GIO` là thư mục được nêu (file nêu nằm trong `files` thì bỏ `~/PANXG-backup/NGAY-GIO`).
  - `ĐẠT:` là bản ở Mac tốt, bản ở máy chủ hỏng. Ở máy chủ, xóa thư mục hoặc file được nêu trong `/var/backups/panxg`, chạy `deploy/backup.sh`, rồi kéo lại.
  - `KHÔNG ĐẠT:` và phía trên có dòng `Thiếu hoặc hỏng` nêu đúng file đó: bản ở Mac hỏng. Chuyển file đó ra thư mục khác (đừng xóa) rồi kéo lại.
  - Kết quả khác thì để nguyên cả hai bên và hỏi người làm code.
- Sau khi script được sửa (có người báo cho bạn), chạy lại lệnh `--install` để lịch dùng bản mới.
- Mac không tự xóa bản cũ. Muốn xóa thì xóa thư mục có tên ngày giờ; giữ nguyên thư mục `files`.
- Muốn dừng lịch: `launchctl bootout gui/$(id -u)/vn.panxg.pull-backup` rồi xóa `~/Library/LaunchAgents/vn.panxg.pull-backup.plist` và thư mục `~/Library/PANXG`.

### Diễn tập khôi phục

Lệnh này dựng một bản thứ hai từ bản sao lưu, kiểm rồi xóa bản đó. Trang thật không bị đụng tới. Chạy trước ngày mở cho học viên, rồi mỗi tháng một lần. **Ở máy Mac, trong thư mục `DEV`, khi Docker Desktop đang mở** (lấy code mới trước bằng `git pull`):

```bash
deploy/restore-drill.sh
```

Lần đầu mất vài phút. Chỉ có **một** kết quả tốt: dòng cuối bắt đầu bằng `ĐẠT:`, kèm ngày giờ của bản sao lưu; hãy xem ngày đó có mới không. `KHÔNG ĐẠT:` nghĩa là bản đó không dùng được. Đọc lý do ở phía trên, chạy `deploy/backup.sh` ở máy chủ, kéo về và thử lại. Vẫn không đạt thì hỏi người làm code, và chưa mở cho học viên.

Muốn tự xem dữ liệu: thêm `--keep`, mở `https://localhost:18443`, đăng nhập bằng email và mật khẩu như trên trang thật (không dùng được Google) và mở một bài đã chấm. Xem xong **phải** gõ `deploy/restore-drill.sh --clean`.

### Khi mất máy chủ

Bài làm sau lần sao lưu cuối không lấy lại được. Mọi thứ trước đó thì làm như sau:

1. Thuê máy chủ mới, trỏ tên miền về IP mới, đăng nhập bằng khóa SSH: mục 1, 2, 3.
2. **Ở máy Mac**, tạm dừng lịch kéo (lệnh ở trên), rồi chép bản sao lưu lên máy chủ mới:

   ```bash
   ssh root@IP-MOI 'apt update && apt install -y git rsync && install -d -m 700 /var/backups/panxg'
   rsync -a --no-owner --no-group ~/PANXG-backup/ root@IP-MOI:/var/backups/panxg/
   ls ~/PANXG-backup
   ```

   Lệnh cuối liệt kê các bản. Chọn thư mục có tên lớn nhất, là bản mới nhất.

3. **Ở máy chủ mới**, thay `NGAY-GIO` bằng tên thư mục đó:

   ```bash
   git clone https://github.com/kh4n9373/IELTS_conquer.git /opt/panxg
   cd /opt/panxg/DEV
   deploy/setup.sh --restore /var/backups/panxg/NGAY-GIO
   ```

   Lệnh hỏi như mục 4; dán lại Google Client ID, gõ lại Gmail và một mật khẩu ứng dụng mới (mục 6). Mọi tài khoản và mật khẩu của học viên như cũ, nhưng ai cũng phải đăng nhập lại. **Không** chạy `deploy/setup.sh` trơn trước lệnh này: máy đã có dữ liệu thì lệnh khôi phục từ chối. Khôi phục xong mà lệnh dừng ở bước sau (ví dụ chứng chỉ) thì sửa theo dòng `DỪNG:` rồi chạy `deploy/setup.sh`, không kèm `--restore`.
4. Vào trang, xem một bài đã chấm. Rồi ở Mac chạy lại `deploy/pull-backup.sh --install root@IP-MOI`.

## 13. Đọc file đề PDF

Phần đọc file PDF của đề gọi là **worker**. Có hai loại PDF:

| Loại PDF | Ai đọc |
|---|---|
| **Có sẵn chữ** (bôi đen và chép được chữ) | Máy chủ tự đọc, khi đã có khóa Gemini. Không cần máy Mac. |
| **Bản scan** (chụp hoặc quét từ giấy), và file đáp án là bản scan | Máy chủ chưa đọc được. File nằm chờ, tới khi bạn chạy worker trên máy Mac. |

> **Phần chữ của đề được gửi cho Gemini (Google) để tách câu hỏi.** Bản thân file PDF thì không gửi. Đề nào không được phép gửi ra ngoài thì đừng tải PDF lên: hãy soạn tay từng câu.

### Bật worker trên máy chủ

1. Tạo một khóa Gemini ở [Google AI Studio](https://aistudio.google.com/apikey). Mỗi đề tốn một ít tiền của khóa đó.
2. **Ở máy chủ**, lúc không có ai thi (trang ngắt vài giây):

   ```bash
   cd /opt/panxg/DEV
   deploy/setup.sh
   ```

   Enter để giữ tên miền, Google Client ID và Gmail. Tới câu hỏi khóa Gemini thì dán khóa, Enter: **màn hình không hiện gì là đúng**. Chờ tới dòng `XONG`.

Xong. File có sẵn chữ đang chờ từ trước được đọc ngay, không phải tải lại. Lần sau chạy `setup.sh` thì bấm Enter là giữ khóa cũ; dán khóa mới là đổi khóa.

Chưa có khóa thì trang vẫn chạy và vẫn tự cập nhật bình thường, chỉ là không có ai đọc PDF. `setup.sh` và `update.sh` nhắc bằng dòng `CHÚ Ý … thiếu GEMINI_API_KEY`.

### Xem và tắt worker trên máy chủ

**Ở máy chủ:**

```bash
docker compose -f deploy/compose.yml ps worker                 # có dòng Up là đang chạy; không có dòng nào là đang tắt
docker compose -f deploy/compose.yml logs --tail 50 worker     # các lỗi gần đây
```

- Log có dòng `MinerU or its models are not installed`: bình thường, vì máy chủ không đọc bản scan.
- Dòng `Gemini did not answer: …, model …` cho biết vì sao Gemini không tách được câu hỏi:
  - `HTTP 400`, `401`, `402` hoặc `403`: thường là khóa sai hoặc hết tiền. Tạo khóa mới rồi chạy lại `deploy/setup.sh`.
  - `HTTP 404`: Google không cho khóa này dùng model đó nữa. Chọn [model khác](https://ai.google.dev/gemini-api/docs/models), ghi dòng `GEMINI_MODEL=<tên model>` trong `deploy/.env` rồi chạy lại `deploy/setup.sh`. Không có dòng này thì worker dùng `gemini-3.5-flash-lite`.
  - `HTTP 5xx` hoặc tên lỗi như `ConnectError`: Google hoặc mạng đang lỗi, chờ rồi thử lại.
- Thử khóa và model ngay: `deploy/smoke.sh`. Lệnh gửi cho Gemini một câu ngắn, không có dữ liệu của trang. Không được thì có dòng `CHÚ Ý` kèm cách sửa. `setup.sh` và `update.sh` cũng tự thử.
- Chữa xong thì đề đã báo "Chưa xử lý được PDF này" phải bấm "Thử lại".
- `quota_exceeded`: khóa hết hạn mức. Worker tự thử lại sau 1 giờ, tối đa ba lần cho mỗi file.
- Lúc cập nhật, worker được đọc nốt file tối đa 2 phút. Không kịp thì file đó được đọc lại sau khoảng 15 phút.

Tắt hẳn: xóa khóa rồi chạy lại `setup.sh`, Enter ở mọi câu hỏi. File tải lên sau đó nằm chờ, không mất:

```bash
sed -i '/^GEMINI_API_KEY=/d' deploy/.env
deploy/setup.sh
```

### Đọc bản scan bằng máy Mac

Phần còn lại của mục 13 **chỉ cần khi bạn muốn đọc bản scan**. Bộ đọc bản scan cần Mac chip Apple. Worker trên Mac lấy file và ghi câu hỏi qua một đường nối SSH riêng. Nó đọc được cả hai loại PDF, và chạy cùng lúc với worker trên máy chủ được: mỗi file chỉ một bên đọc.

### Cài một lần

Cần Mac chip Apple (M1 trở lên), còn trống khoảng 3 GB ổ đĩa và 6 GB bộ nhớ.

1. **Bật FileVault** (System Settings > Privacy & Security). Từ bước 6, máy Mac này giữ khóa mở được dữ liệu của trang. Chưa bật thì ai lấy được máy là lấy được khóa.
2. Máy chủ phải có bản mới nhất: mục 8.
3. Cài `uv`, chương trình tải các phần mà worker cần. **Ở máy Mac:**

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

   Xong thì đóng cửa sổ Terminal và mở cửa sổ mới.
4. Cài MinerU, phần đọc bản scan. Tải khoảng 1,6 GB. **Ở máy Mac, trong thư mục `DEV`**, gõ từng dòng:

   ```bash
   git switch main && git pull
   cd ocr
   uv sync --locked
   MINERU_HOME="$PWD/home" uv run mineru-kit models download --tier standard --source huggingface
   cd home/models
   shasum -a 256 -c ../../models.sha256
   cd ../../..
   ```

   Lệnh `shasum` in nhiều dòng, **mọi dòng phải kết thúc bằng `OK`**. Có dòng khác thì gõ lại dòng tải (`MINERU_HOME=…`, trong thư mục `ocr`) rồi kiểm lại; vẫn vậy thì đừng dùng, hỏi người làm code.
5. Tạo một khóa Gemini ở [Google AI Studio](https://aistudio.google.com/apikey). **Không có khóa này thì worker không chạy**, và không đọc file nào, kể cả bản scan. Mỗi đề tốn một ít tiền của khóa đó.
6. **Ở máy Mac, trong thư mục `DEV`:**

   ```bash
   deploy/worker.sh --setup root@IP
   ```

   Lệnh hỏi khóa Gemini; dán vào thì không hiện gì. Dòng cuối phải là `XONG. Chạy worker: deploy/worker.sh`.

Lệnh `--setup` làm ba việc:

- Tạo một khóa SSH riêng cho worker ở `~/.ssh/panxg-tunnel`.
- Trên máy chủ, tạo người dùng `panxg-tunnel` chỉ dùng được với khóa đó. Khóa chỉ mở được cổng database và kho file, và hỏi được máy chủ đang chạy bản nào. Nó không gõ được lệnh, không mở được cổng khác, không tạo được file, và chỉ có tối đa hai kết nối cùng lúc nên không làm nghẽn được trang. Cài đặt SSH, tường lửa và người dùng khác trên máy không bị đổi.
- Tạo cho worker một quyền riêng trong database, đủ để đọc đề và ghi câu hỏi. Quyền này không đăng nhập thay ai được và không xem được mật khẩu. Rồi chép mật khẩu của nó và khóa kho file thẳng vào file `deploy/worker.env` trên Mac, không hiện ra màn hình. **Không gửi file này cho ai, không dán vào chat với AI.**

Chạy lại lệnh khi đổi tên miền, đổi máy chủ hoặc khôi phục sang máy chủ mới. Khóa Gemini đã nhập được giữ lại: bấm Enter.

### Chạy worker trên máy Mac

**Ở máy Mac, trong thư mục `DEV`:**

```bash
deploy/worker.sh
```

- Dòng đầu tiên ghi worker nối tới trang nào. Thấy `Đang chờ file đề` là đang chạy.
- **Giữ cửa sổ đó mở, cắm sạc, đừng gập máy.** Lệnh giữ cho Mac không tự ngủ, nhưng gập máy thì Mac vẫn ngủ và worker dừng đọc. Mở máy ra thì nó tự chạy tiếp.
- Mất mạng thì worker tự nối lại, không cần làm gì. Trong lúc đó cửa sổ hiện nhiều dòng `WARNING:psycopg.pool:error connecting…` hoặc `ERROR:npa.ocr:OCR worker loop error…`: **bình thường**, chờ dòng `Đã nối lại`. File đang đọc dở được đọc lại sau tối đa 15 phút.
- **Dừng: bấm Ctrl+C.** Đang đọc dở một file thì worker đọc nốt rồi mới dừng, có thể tới 15 phút. Bấm Ctrl+C lần nữa là dừng ngay, và file đó sẽ được đọc lại sau.
- Chỉ chạy ở một cửa sổ, trên một máy.
- Worker không viết Lời giải thích, trừ khi bạn sửa `deploy/worker.env` thành `AI_EXPLANATIONS=1` (việc này tốn tiền, và máy chủ cũng phải bật cùng giá trị).

### Khi máy chủ lên bản mới

Worker ghi thẳng vào database, nên code trên Mac phải hiểu đúng database của máy chủ. Worker so hai bản lúc khởi động, rồi mỗi phút một lần. Sau khi mất mạng hay mở máy ra, nó so trước rồi mới đọc file tiếp. Nó hỏi thẳng máy chủ, nên GitHub hỏng cũng không sao:

- **Bản mới không đổi database:** worker chạy tiếp, không cần làm gì.
- **Bản mới có đổi database:** worker dừng ngay, Mac hiện một cửa sổ báo. Lấy code mới rồi chạy lại. **Ở máy Mac, trong thư mục `DEV`:**

  ```bash
  git switch main && git pull
  deploy/worker.sh
  ```

- Máy Mac mới hơn máy chủ, và có đổi database: worker không chạy. Chờ máy chủ cập nhật xong rồi chạy lại.
- `Chưa hỏi được máy chủ đang chạy bản nào`: worker tự hỏi lại. Quá 5 phút vẫn không được thì nó dừng, vì không biết database có đổi không. Xem `deploy/auto-update.sh --status` ở máy chủ rồi chạy lại worker.
- Code trên Mac chưa được merge, hoặc đang sửa dở: worker không chạy với trang thật.

### Khi không có worker nào chạy

- **Học viên không bị ảnh hưởng:** thi, nộp, chấm, xem điểm và nhận xét vẫn bình thường.
- **Giáo viên tải PDF lên** thì file nằm chờ, không mất. Chờ quá 15 phút, trang báo "Hệ thống đọc đề đang chưa chạy" và chỉ cách tự soạn đề. Bản scan thì trang báo ngay "PDF này là bản scan nên trang chưa đọc được". Riêng file đang đọc dở lúc worker dừng thì trang vẫn hiện là đang đọc. Bật worker lên là các file được đọc lần lượt.
- Trang báo **"Chưa xử lý được PDF này"** là đã thử ba lần không được. Giáo viên bấm "Thử lại", hoặc tự thêm câu hỏi.

### Lệnh báo lỗi

- `DỪNG:` thì làm theo dòng đó.
- Dòng `Gemini did not answer: …, model …` cho biết vì sao Gemini không tách được câu hỏi:
  - `HTTP 400`, `401`, `402` hoặc `403`: thường là khóa sai hoặc hết tiền. Tạo khóa mới, chạy lại lệnh `--setup`, rồi chạy lại worker.
  - `HTTP 404`: Google không cho khóa này dùng model đó nữa. Chọn [model khác](https://ai.google.dev/gemini-api/docs/models), ghi dòng `GEMINI_MODEL=<tên model>` trong `deploy/worker.env` trên máy Mac rồi chạy lại worker. Không có dòng này thì worker dùng `gemini-3.5-flash-lite`.
  - `HTTP 5xx` hoặc tên lỗi như `ConnectError`: Google hoặc mạng đang lỗi, chờ rồi thử lại.
- `quota_exceeded`: khóa Gemini hết hạn mức. Worker tự thử lại sau 1 giờ, tối đa ba lần cho mỗi file.
- `không nối được tới máy chủ`: thử `ssh root@IP`. Vào được thì chạy lại lệnh `--setup`.
- `Host key verification failed` hoặc `REMOTE HOST IDENTIFICATION HAS CHANGED`: máy trả lời ở IP đó không phải máy chủ đã biết.
  - Bạn **vừa cài lại hệ điều hành** của máy chủ, hoặc vừa thuê máy mới có cùng IP: đó là lý do. **Ở máy Mac**, gõ `ssh-keygen -R IP`, rồi `ssh root@IP` và trả lời `yes`, rồi chạy lại lệnh `--setup`.
  - **Bạn không làm gì cả: dừng lại, đừng gõ lệnh trên.** Có thể có người đứng giữa. Hỏi nhà cung cấp máy chủ trước.
- `cổng 25432 hoặc 29000 … đang bận`: worker đang chạy ở cửa sổ khác, hoặc bạn đang diễn tập khôi phục trên máy Mac này. Hai việc đó không chạy cùng lúc được.
- `máy chủ không cho worker biết nó đang chạy bản nào`: làm theo các dòng mà lệnh in ra.

### Gỡ worker của máy Mac

**Ở máy chủ**, lệnh này xóa người dùng `panxg-tunnel`, khóa của nó và quyền của worker đó trong database, không đụng tới thứ khác. Trang và worker trên máy chủ vẫn chạy:

```bash
/opt/panxg/DEV/deploy/add-tunnel-user.sh --remove
```

**Ở máy Mac, trong thư mục `DEV`:** `rm deploy/worker.env ~/.ssh/panxg-tunnel ~/.ssh/panxg-tunnel.pub`.

**Mất máy Mac, hoặc nghi có người đọc được file trên đó, thì lệnh này chưa đủ: làm mục 14.**

## 14. Khi mất máy Mac hoặc lộ mật khẩu

Làm ngay, lần lượt từ trên xuống. Không cần máy Mac cũ. Học viên không mất bài.

> **Chỉ lộ một mật khẩu** (ví dụ lỡ gửi file `deploy/worker.env` hay `deploy/.env` cho ai đó) mà máy Mac vẫn ở chỗ bạn thì chỉ làm **bước 5, 6 và 9**. Lộ `deploy/.env` thì đổi thêm mật khẩu ứng dụng Gmail ở bước 7.

1. **Bằng điện thoại:** mở [iCloud Find Devices](https://www.icloud.com/find), chọn máy Mac đó, bấm **Mark As Lost**, rồi **Erase This Device**.
2. **Khóa tài khoản nhà cung cấp máy chủ, rồi vào máy chủ.** Ở trang của nhà cung cấp, đổi mật khẩu và đăng xuất mọi thiết bị. Phải làm trước: máy Mac đó còn đăng nhập ở đây thì người lấy máy đặt lại được mật khẩu `root` sau khi bạn đã làm xong các bước dưới. Thư của tài khoản này về Gmail đang mở trên máy Mac đó thì làm phần Google ở bước 7 trước nữa.

   Có máy khác vào được bằng SSH thì dùng máy đó. Không có thì vào trang của nhà cung cấp máy chủ, mở màn hình máy chủ ("Console", "VNC") và đăng nhập `root`. Quên mật khẩu `root` thì trang đó có nút đặt lại. Rồi gõ:

   ```bash
   cd /opt/panxg/DEV
   systemctl disable --now panxg-auto-update.timer
   ```

   Dòng thứ hai tắt tự cập nhật: máy Mac đó có thể còn đăng nhập GitHub, và máy chủ tự lấy mọi thứ được merge ở đó.
3. **Gỡ khóa SSH của máy Mac đó.** Phải làm trước bước 5, vì còn khóa này là còn đọc được mật khẩu mới. **Ở máy chủ:**

   ```bash
   cat -n /root/.ssh/authorized_keys
   ```

   Mỗi dòng là một khóa, cuối dòng thường có tên máy. Tìm dòng của máy Mac bị mất (và dòng nào không ai nhận ra). **Dòng của người khác thì để nguyên.** Xóa bằng lệnh dưới, thay `SO` bằng số ở đầu dòng; mỗi lần một dòng, xem lại rồi mới xóa dòng tiếp:

   ```bash
   sed -i.cu 'SOd' /root/.ssh/authorized_keys
   cat -n /root/.ssh/authorized_keys
   ```

   Lỡ xóa nhầm: `cp /root/.ssh/authorized_keys.cu /root/.ssh/authorized_keys` trả lại dòng vừa xóa. Bạn vào máy chủ bằng tên khác `root` (ví dụ `ubuntu`) thì làm thêm với `/home/ubuntu/.ssh/authorized_keys`, và ở bước 4 gõ thêm lệnh đó với `ubuntu` thay cho `root`.
4. **Ngắt các cửa sổ SSH đang mở.** Gỡ khóa không ngắt được cửa sổ đã vào từ trước. Lệnh này ngắt mọi cửa sổ SSH của `root`, kể cả của bạn và của người khác; ai còn khóa thì vào lại được ngay:

   ```bash
   pkill -f '^sshd(-session)?: root@'
   ```

   Mật khẩu `root` từng lưu trên máy Mac đó thì đổi luôn: gõ `passwd`.
5. **Đổi mật khẩu và đuổi mọi phiên đăng nhập.** Một lệnh làm hết. **Ở máy chủ:**

   ```bash
   cd /opt/panxg/DEV
   deploy/new-passwords.sh
   ```

   Gõ `doi` khi lệnh hỏi. Lệnh gỡ khóa của worker, sao lưu một bản, đổi mật khẩu của database và kho file, hủy mọi phiên đăng nhập và mọi link đặt mật khẩu, rồi thử lại xem mật khẩu cũ đã hết dùng được chưa. Trang ngắt khoảng một phút, và ai cũng phải đăng nhập lại. Bài đã lưu còn nguyên.

   Dòng cuối phải là `XONG`. Dòng `DỪNG:`, mất kết nối hay mất điện giữa chừng thì **gõ lại đúng lệnh đó**. Không sửa tay file `deploy/.env`.
6. **Xóa khóa AI:** mở [Google AI Studio](https://aistudio.google.com/apikey), xóa khóa Gemini đang dùng. Có dùng Groq thì xóa cả khóa ở [Groq](https://console.groq.com/keys). Khóa còn thì người khác tiêu tiền của bạn được. Máy chủ ngừng đọc PDF cho tới khi có khóa mới: tạo khóa rồi chạy `deploy/setup.sh` (mục 13).
7. **Các tài khoản đã đăng nhập trên máy Mac đó:** đổi mật khẩu và đăng xuất mọi thiết bị.
   - **GitHub:** ở [Sessions](https://github.com/settings/sessions) bấm *Revoke* máy đó, ở [SSH keys](https://github.com/settings/keys) xóa khóa của máy đó, ở [Tokens](https://github.com/settings/tokens) xóa mọi token, ở [Applications](https://github.com/settings/applications) thu hồi các ứng dụng. Rồi xem `main` có thay đổi nào không phải của bạn không.
   - **Google:** ở [Thiết bị](https://myaccount.google.com/device-activity) đăng xuất máy đó. Xóa [mật khẩu ứng dụng](https://myaccount.google.com/apppasswords) của Gmail gửi thư, rồi làm lại phần Gmail ở mục 6.
   - Nơi quản lý tên miền.
8. **Mật khẩu admin của trang.** Trình duyệt trên máy Mac đó có thể đã lưu. **Ở máy chủ**, lấy link đặt mật khẩu mới cho chính bạn, thay bằng email admin:

   ```bash
   docker compose -f deploy/compose.yml exec api npa-password-link ban@example.com
   ```

   Vào trang quản trị xem có giáo viên nào bạn không biết không.
9. **Xem lại đề.** Mật khẩu của worker sửa được đề, đáp án và file đề, mà không để lại dấu vết. Mở từng Đề đang giao, so câu hỏi, đáp án và file PDF với bản gốc của bạn. Không còn bản gốc thì xem lại bản sao lưu làm **trước lúc bị lộ**: mục 12, lệnh `deploy/restore-drill.sh --keep <thư mục của bản đó>` (không ghi thư mục thì nó lấy bản mới nhất). Đáp án đã bị sửa thì điểm của các bài nộp sau đó cũng có thể sai.
10. **Máy chủ còn người khác quản lý hoặc chạy thứ khác thì báo họ ngay.** Khóa ở bước 3 mở được cả máy.

**Khi nào phải bỏ hẳn máy chủ đó:** máy Mac bị mất lúc đang mở khóa, hoặc chưa bật FileVault, **và** khóa SSH của bạn không có mật khẩu. Khi đó người lấy máy đã có thể vào máy chủ với toàn quyền và để lại lối vào khác. Đổi mật khẩu không đủ: thuê máy mới và khôi phục từ một bản sao lưu làm **trước lúc mất máy** (mục 12, "Khi mất máy chủ"). Máy Mac cũng có `~/PANXG-backup`, là tên, email và bài làm của học viên. Dữ liệu đã lộ thì không lấy lại được, nên hãy báo cho họ.

**Khi có máy Mac mới:**

1. Tạo khóa SSH như mục 3. Lệnh `ssh-copy-id` bị từ chối vì máy chủ đã tắt đăng nhập bằng mật khẩu thì vào màn hình máy chủ như bước 2, gõ `rm /etc/ssh/sshd_config.d/00-panxg.conf && systemctl restart ssh`, rồi làm lại mục 3 từ đầu tới hết.
2. Cài lại lịch kéo bản sao lưu (mục 12) và worker (mục 13).
3. Xong bước 7 rồi mới bật lại tự cập nhật, ở máy chủ: `systemctl enable --now panxg-auto-update.timer`.
