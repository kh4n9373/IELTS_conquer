# Thiết kế Sprint 7: Không gian lớp học kiểu Microsoft Teams

Ngày: 2027-01-01. Thuật ngữ sản phẩm theo `CONTEXT.md`. Trạng thái: **Đã chốt với CEO (19/19 điểm thiết kế)**; chưa triển khai code (chờ đóng Sprint 6, tách backlog và duyệt canvas UI).

## 1. Vì sao & Tầm nhìn

Hiện tại mỗi **Lớp** (`Classroom`) chỉ phục vụ việc giao đề và làm bài. Sprint 7 mở rộng lớp học thành không gian học tập và trao đổi trọn vẹn tương tự **Microsoft Teams**: giáo viên, học viên và trợ lý AI trò chuyện tức thì theo lớp, chia sẻ & quản lý tài liệu học tập (PDF, Word, ảnh, MP3), hỗ trợ nhiều giáo viên cùng dạy và phân quyền linh hoạt cho học viên.

## 2. Chia đợt phát hành (Phasing)

- **Sprint 7a (Đợt 1 — Nền tảng lớp học & Cộng tác):**
  1. Nhiều giáo viên trong một lớp (Owner + Co-teacher) và phân quyền chi tiết cho học viên.
  2. Bố cục mới của Lớp (4 tab: **Trò chuyện**, **Bài thi & Luyện tập**, **Tài liệu**, **Thành viên & Quyền** + thanh danh sách lớp bên trái kèm số tin chưa đọc).
  3. Hệ thống Chat nhóm lớp tức thì (WebSocket real-time theo *System Design Interview*, Ch. 12) với 1 kênh mặc định `Chung` (`General`), DB sẵn sàng cho đa kênh.
  4. Trợ lý AI cơ bản trong chat nhóm lớp (gọi bằng `@AI` / `@PANXG` hoặc nút "Hỏi AI").
  5. Kho tài liệu lớp (thư mục lồng nhau tối đa 3 cấp + thư mục đọc-chỉ `File từ Chat`, đính kèm file trong chat, xem ảnh/PDF và phát MP3 ngay trên trình duyệt).
- **Sprint 7b (Đợt 2 — Nhắn riêng & Trợ lý AI riêng của lớp):**
  1. Tìm kiếm người dùng trong **cùng lớp** và nhắn riêng 1-1 (DM).
  2. Khung nhắn riêng 1-1 với AI Agent của từng lớp (sẵn cổng/seam để cắm bộ nhớ lớp khi CEO chốt thiết kế bộ nhớ sau).
  3. (Tùy chọn sau đó) Mở nút tạo nhiều kênh trong lớp và Web Push trình duyệt.

## 3. Vai trò, Nhiều giáo viên & Phân quyền lớp

### 3.1. Nhiều giáo viên (Multi-teacher)
- Mỗi lớp có **1 Giáo viên chính (`owner`)** và **nhiều Giáo viên cùng dạy (`co_teacher`)**.
- Cả Owner và Co-teacher đều có quyền: giao Đề (`Assignment`), chấm/chữa bài, quản lý Kho tài liệu, nhắn & kiểm duyệt Chat lớp, tạo link mời học viên, và phân quyền cho học viên.
- Riêng **lưu trữ lớp (`archive`)** và **thêm/gỡ giáo viên khác** chỉ `owner` hoặc `admin` thực hiện được.
- **Cách thêm Co-teacher:** Owner/Admin thêm bằng **email của tài khoản giáo viên đã tồn tại** trên hệ thống (không dùng link mời để tránh lộ link).

### 3.2. Phân quyền học viên (Delegated Student Permissions)
Giáo viên có thể bật/tắt riêng từng quyền cho từng học viên trong lớp (lưu dạng tập mã quyền trên `class_members`):
1. `files.manage` — tạo/đổi tên/xóa thư mục, tải lên/xóa tài liệu trong Kho tài liệu lớp.
2. `chat.moderate` — ghim tin nhắn, xóa tin nhắn vi phạm của người khác trong chat lớp.
3. `chat.announce` — được nhắn tin ngay cả khi lớp bật chế độ "Chỉ giáo viên nhắn".
4. `members.invite` — tạo và xem link mời học viên vào lớp.

## 4. Chống gian lận khi đang thi

Áp dụng nhất quán với luật Hỏi đáp trong `CONTEXT.md`:
- Khi học viên đang có một **Lượt làm (`Attempt`)** ở chế độ **Thi (`exam`)** còn giờ (tính cả 30 giây Thời gian ân hạn), **khóa toàn bộ Chat (nhóm, DM, AI) và Kho tài liệu** của học viên đó (cả API REST lẫn WebSocket).
- Chế độ **Luyện tập (`practice`)** không bị khóa.

## 5. Kiến trúc hệ thống Chat (theo *System Design Interview*, Alex Xu Ch. 12)

Giữ đúng toàn bộ mô hình logic & giao thức của Ch. 12, triển khai gọn trên hạ tầng VPS dùng chung hiện tại (Docker Compose: Caddy, FastAPI, Worker, Postgres 17, MinIO + thêm **Redis** gọn nhẹ cho pub/sub và presence TTL), tách sạch module `chat` để có thể tách thành container `chat-server` độc lập sau này mà không viết lại:

- **Stateful WebSocket (`FastAPI WebSocket` + `Redis Pub/Sub`):** mỗi phiên kết nối duy trì kênh WebSocket cho tin nhắn real-time; fan-out theo `channel_id` (lớp học quy mô nhỏ–vừa nên fan-out trực tiếp rất nhẹ).
- **Thứ tự tin nhắn & Đồng bộ khi mất mạng:** mỗi tin nhắn có `message_id` tăng đơn điệu (monotonic / Snowflake-style `BIGINT` theo thời gian), hỗ trợ **cursor sync** (`after_message_id`) khi reconnect để không bao giờ rớt tin nhắn.
- **Presence & Typing indicator:** heartbeat mỗi 30 giây, lưu trạng thái Online/Offline bằng **Redis TTL 60 giây**; sự kiện "đang nhập..." (`typing`) phát nhẹ qua WebSocket/Redis, không ghi xuống Postgres.
- **Thông báo ngoại tuyến (Đợt 1):** lưu `last_read_message_id` theo từng `(user_id, channel_id)` để hiển thị **badge số tin chưa đọc** và đồng bộ ngay khi mở lại web. (Web Push để đợt sau.)
- **Lưu trữ media:** file đính kèm upload vào **MinIO** (giống luồng đề thi hiện có), kiểm tra quyền thành viên lớp khi tải xuống/xem.
- **Đa kênh:** thiết kế bảng `channels` theo `class_id` ngay từ đầu; Đợt 1 tự động tạo và hiển thị 1 kênh mặc định `Chung` (`General`).

### 5.1. Tính năng tin nhắn & kiểm duyệt (Đợt 1)
- Dòng chat liền mạch: văn bản, đính kèm tối đa **5 file/tin nhắn**, trả lời trích dẫn (**Reply**), sửa/xóa tin nhắn của chính mình, **ghim tin nhắn (Pin)**, cảm xúc cơ bản (`👍 ❤️ 😂 🙏 🔥`), và chế độ **"Chỉ giáo viên nhắn" (Mute chat)**.

## 6. Trợ lý AI trong lớp (Giai đoạn 1 — API chatbot cơ bản)

- Dùng lại hạ tầng **Gemini (`gemini-3.5-flash-lite`)** sẵn có, bật/tắt bằng **công tắc môi trường riêng** (độc lập với `AI_EXPLANATIONS`).
- **Trong Chat nhóm lớp (Đợt 1):** AI chỉ trả lời khi được gọi rõ ràng (`@AI` / `@PANXG` hoặc nút "Hỏi AI"), gửi kèm **10–15 tin nhắn gần nhất của kênh** làm ngữ cảnh (tuyệt đối không gửi đề thi hay bảng đáp án), hiển thị nhãn `AI` rõ ràng. Áp dụng giới hạn tần suất (ví dụ **20 lượt/giờ/lớp**, **5 lượt/giờ/học viên**) để bảo vệ quota.
- **Trong DM với AI Agent của lớp (Đợt 2):** mỗi lớp có 1 khung chat 1-1 riêng tư giữa từng người dùng với AI Agent của lớp đó (tách biệt với Hỏi đáp từng câu thi). Tách riêng tầng `ClassAgentService` để sau này cắm **bộ nhớ lớp** do CEO thiết kế mà không sửa DB chat hay giao diện.

## 7. Kho tài liệu lớp & Đính kèm file

- **Cấu trúc:** cây thư mục lồng nhau **tối đa 3 cấp**; mọi file gửi trong Chat tự động xuất hiện trong 1 thư mục hệ thống đọc-chỉ **`File từ Chat`** trong tab Tài liệu (giống Microsoft Teams).
- **Định dạng & giới hạn:** hỗ trợ **PDF, Word (`.docx`), ảnh (PNG/JPEG/WebP), file nghe MP3**; tối đa **25 MB/file**.
- **Xem/nghe trực tiếp trên trình duyệt:** lightbox cho ảnh, trình xem PDF sẵn có, trình phát `<audio>` cho MP3; file `.docx` bấm để tải về.
- **Hạn mức & dọn dẹp:** mặc định **2 GB/lớp** (Admin chỉnh được) để bảo vệ ổ đĩa VPS dùng chung và thời gian sao lưu mỗi đêm; tự dọn file trên MinIO khi tài liệu hoặc tin nhắn đính kèm bị xóa hẳn.

## 8. Vòng đời thành viên, Lưu trữ lớp & Quy tắc DM (Đợt 2)

- **Rời lớp / bị gỡ khỏi lớp:** mất quyền truy cập Chat và Kho tài liệu ngay lập tức; tin nhắn & file đã gửi trước đó vẫn được giữ lại để không đứt mạch lớp.
- **Lớp bị lưu trữ (`archived`):** Chat và Kho tài liệu chuyển sang **chỉ đọc (read-only)** — xem lại lịch sử và tải tài liệu được, không gửi tin hay tải file mới.
- **Tìm người dùng & DM (Đợt 2):**
  - Học viên chỉ tìm và nhắn riêng 1-1 được với người **cùng lớp** (cả giáo viên lẫn học viên khác).
  - Có nút **tắt thông báo** và **chặn học viên khác** (không chặn được giáo viên của mình).
  - Nếu hai người không còn học chung lớp nào nữa, khung DM cũ tự chuyển sang **chỉ đọc**.

## 9. Trình tự triển khai sau khi đóng Sprint 6

1. Chạy `/sprint-plan` chia nhỏ **Sprint 7a** thành các issue độc lập theo lát mỏng (ví dụ: Multi-teacher + Permissions → Class Files + MinIO quota → Redis + WebSocket Chat core → Chat UI & Class Hub 4 tabs → Basic AI `@AI` trong lớp).
2. Vẽ **1 vòng canvas UI** (`needs-design`) cho bố cục Class Hub 4 tab + Chat + Kho tài liệu để CEO duyệt trước khi code giao diện.
3. Chốt thiết kế bộ nhớ AI Agent cùng CEO trước khi vào **Sprint 7b**.
