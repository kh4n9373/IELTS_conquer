# Giữ các luật vào thi và lưu bài trong hàm SQL

Giờ mở, hạn nộp, số lượt và quyền ghi được kiểm trong các hàm SQL như `attempt_start` và `attempt_save`. Chúng ta giữ chúng ở đó và gọi qua một port, dù DDD thường đưa mọi luật vào `domain`: các hàm này cũng là lớp chặn học viên đọc đáp án, vì vai trò học viên không có quyền trên bảng đáp án.

Chuyển sang Python sẽ cần migration, nới quyền database và tự xử lý lại việc khóa khi nhiều yêu cầu đến cùng lúc.

## Hệ quả

- `Attempt` không thuần DDD; test của các luật này cần database thật.
- Hàm SQL báo lỗi bằng tên cố định. Tầng `infrastructure` đổi tên đó thành `DomainError`, rồi một bảng duy nhất đổi sang HTTP status.
