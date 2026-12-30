# Worker ở máy Mac, nối tới máy chủ qua SSH

MinerU chỉ chạy tốt trên Mac chip Apple ([ADR 0004](0004-doc-de-scan-bang-mineru-tren-may.md)), còn máy chủ là máy Linux nhỏ không có GPU. Vì vậy worker ở lại máy Mac của CEO, chạy bằng tay (`DEV/deploy/worker.sh`), và chạm tới database, kho file của máy chủ qua đường hầm SSH. Hai cổng đó không mở ra Internet.

Khóa SSH của worker thuộc người dùng riêng `panxg-tunnel`. Các tùy chọn trong `authorized_keys` của người dùng này giới hạn khóa, nên không phải sửa `sshd_config` của máy chủ dùng chung. Đã thử trên sshd của Ubuntu 24.04:

- `permitopen` chặn mọi cổng khác, `-D`, và cả socket Unix.
- `restrict,port-forwarding` **vẫn cho `-R` mở cổng trên máy chủ**. `permitlisten` không có giá trị "không cổng nào", nên chỉ cho cổng 1, là cổng chỉ root mở được.
- `command` thay mọi lệnh bằng việc in ra bản đang chạy. Vì sshd chạy nó qua shell, người dùng có `/bin/sh`, không phải `nologin`.

Worker ghi thẳng SQL, mà máy chủ tự cập nhật còn máy Mac thì không. `worker.sh` so hai commit lúc khởi động và mỗi phút một lần: giữa hai bản không có migration thì chạy tiếp, có thì dừng ngay và nói phải gõ gì. Dừng ở mọi khác biệt thì an toàn hơn chút ít, nhưng sẽ tắt worker sau hầu hết các lần merge. Tự lấy code mới thì đụng vào thư mục CEO đang làm việc.

## Phương án khác

- **Thuê máy Mac chạy suốt ngày:** không phụ thuộc máy của CEO, nhưng tốn tiền hằng tháng và đặt mật khẩu ở thêm một nơi. Xem lại khi nhiều giáo viên tải đề mỗi ngày.
- **Chỉ gõ tay hoặc nhập từ AI:** vẫn dùng được khi worker tắt, nhưng chậm với đề dài.
- **API nhận kết quả từ worker thay cho SQL:** bỏ được đường hầm và việc so bản, nhưng phải viết lại phần giữ việc và phân quyền.

## Hệ quả

- Không có worker thì file chờ. Học viên không bị ảnh hưởng.
- Gập máy là worker ngừng đọc. Chưa tự chạy khi mở máy.
- Ai lấy được máy Mac thì có quyền `npa_app` trên database và mọi quyền trên kho file. Gỡ bằng `add-tunnel-user.sh --remove`, nhưng mật khẩu đã lộ thì vẫn phải đổi.
- Khóa vẫn đặt được file socket của chính nó trong `/tmp` máy chủ (`-R` với đường dẫn). Chỉ root và người dùng đó mở được file này; chặn hẳn thì phải sửa `sshd_config`.
