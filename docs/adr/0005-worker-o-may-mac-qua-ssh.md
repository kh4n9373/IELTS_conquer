# Worker ở máy Mac, nối tới máy chủ qua SSH

> Từ issue #358, máy chủ tự đọc PDF có lớp chữ ([ADR 0006](0006-may-chu-tu-doc-pdf-co-lop-chu.md)). Worker ở máy Mac chỉ còn cần cho bản scan. Phần đường hầm dưới đây không đổi.

MinerU chỉ chạy tốt trên Mac chip Apple ([ADR 0004](0004-doc-de-scan-bang-mineru-tren-may.md)), còn máy chủ là máy Linux nhỏ không có GPU. Vì vậy worker ở lại máy Mac của CEO, chạy bằng tay (`DEV/deploy/worker.sh`), và chạm tới database, kho file của máy chủ qua đường hầm SSH. Hai cổng đó không mở ra Internet.

Khóa SSH của worker thuộc người dùng riêng `panxg-tunnel`. Các tùy chọn trong `authorized_keys` không đủ để giới hạn nó (đã thử trên sshd của Ubuntu 24.04): khóa nào được chuyển tiếp cổng thì cũng tạo được bao nhiêu file socket tùy ý trong `/tmp` bằng `-R`, và mở được bao nhiêu kết nối tùy ý tới database, kể cả khi không có mật khẩu. Máy chủ dùng chung với phần mềm khác nên không sửa `sshd_config`.

Vì vậy khóa đó **không được chuyển tiếp gì** (`restrict`), chỉ chạy được một lệnh, và lệnh đó là **một sshd riêng của ta** (`sshd -i`, cài đặt trong `/var/lib/panxg-tunnel`, chạy bằng người dùng đó, không có quyền root). `worker.sh` mở một kết nối SSH bên trong kết nối SSH. sshd riêng này:

- chỉ mở `127.0.0.1:15432` và `:19000`; không `-R`, không socket Unix, không lệnh nào ngoài việc nói bản đang chạy;
- có tối đa hai kết nối cùng lúc, mỗi kết nối tối đa 40 file mở, nên tới database được khoảng 66 kết nối, trong khi database nhận 100;
- tự ngắt sau 45 giây khi Mac biến mất.

Ngoài ra `TasksMax` trên slice của người dùng đó giới hạn số kết nối SSH để không. Người chỉ giữ khóa vẫn làm được một việc: chiếm cả hai chỗ, khiến worker không nối được. Trang không bị ảnh hưởng.

Trong database worker dùng vai riêng `npa_worker`, do `add-tunnel-user.sh` tạo (`DEV/deploy/worker-role.sql`), không phải `npa_app`: nó làm được việc của mọi giáo viên nhưng không tạo được phiên đăng nhập, không xem hay đổi được mật khẩu, không vào được vai admin và học viên. Vai này **không nằm trong migration**: chỉ máy chủ có worker mới cần, và bản có migration mà hỏng thì máy chủ không tự quay lại. Đổi lại, một migration tạo lại hàm `app.ocr_*` hay `app.explain_*` sẽ làm mất quyền trên hàm đó; worker phải khởi động lại sau mỗi migration, và lúc đó báo thiếu quyền và bảo chạy lại `--setup`.

Worker ghi thẳng SQL, mà máy chủ tự cập nhật còn máy Mac thì không. Máy chủ nói cả commit lẫn mã băm của thư mục migration, nên `worker.sh` so được mà không cần GitHub: lúc khởi động, mỗi phút một lần, và sau mỗi lần nối lại, trước khi mở cổng database. Thư mục giống nhau thì chạy tiếp, khác thì dừng ngay và nói phải gõ gì. Năm phút không hỏi được thì cũng dừng. Dừng ở mọi khác biệt thì an toàn hơn chút ít, nhưng sẽ tắt worker sau hầu hết các lần merge. Tự lấy code mới thì đụng vào thư mục CEO đang làm việc.

## Phương án khác

- **Thuê máy Mac chạy suốt ngày:** không phụ thuộc máy của CEO, nhưng tốn tiền hằng tháng và đặt mật khẩu ở thêm một nơi. Xem lại khi nhiều giáo viên tải đề mỗi ngày.
- **Sửa `sshd_config` (`Match User panxg-tunnel`):** đơn giản hơn một sshd riêng, nhưng là cài đặt chung của máy, và vẫn không giới hạn được số kết nối tới database.
- **Chỉ gõ tay hoặc nhập từ AI:** vẫn dùng được khi worker tắt, nhưng chậm với đề dài.
- **API nhận kết quả từ worker thay cho SQL:** bỏ được đường hầm và việc so bản, nhưng phải viết lại phần giữ việc và phân quyền.

## Hệ quả

- Không có worker thì file chờ. Học viên không bị ảnh hưởng.
- Gập máy là worker ngừng đọc. Chưa tự chạy khi mở máy.
- Ai lấy được `worker.env` và khóa thì đọc, sửa được dữ liệu của mọi giáo viên và có mọi quyền trên kho file. Máy Mac của CEO còn có khóa SSH quản trị, tức là toàn quyền trên máy chủ. Vì vậy khi mất máy thì làm cả mục 14 của `HUONG_DAN.md`, và `DEV/deploy/new-passwords.sh` đổi mật khẩu.
