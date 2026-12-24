# Chia backend theo ngữ cảnh, rồi theo tầng

Luật nghiệp vụ, SQL và HTTP đang nằm chung trong từng hàm route, nên sửa một luật phải đọc cả ba và nhiều luật bị chép lại. Chúng ta chia `npa_api` theo ngữ cảnh nghiệp vụ trước (`shared`, `grading`, `authoring`, `delivery`, `review`, `tutoring`, `classroom`, `identity`), rồi chia `domain`, `application`, `infrastructure`, `api` bên trong; tầng nào không cần thì không tạo.

- `api` và `infrastructure` gọi `application`, `application` gọi `domain`; không có chiều ngược lại. Chỉ các điểm vào (`app.py`, `bootstrap.py`, `worker.py`...) nối phần cụ thể với nhau.
- `grading`, `authoring`, `delivery`, `review` không import `tutoring`: AI hỏng không được ảnh hưởng tới thi và điểm.
- `DEV/backend/tests/test_architecture.py` giữ các luật này. Trong lúc refactor, module cũ được miễn trừ theo danh sách từng file; danh sách này đã rỗng từ #128 và không thêm lại.

## Phương án đã loại

- Chia theo tầng trước (`domain/`, `routes/`... cho toàn bộ): mỗi thay đổi vẫn chạm mọi thư mục.
- Thêm ORM, event bus, thư viện DI hoặc tách microservice: thêm máy móc mà không thêm luật nào.
