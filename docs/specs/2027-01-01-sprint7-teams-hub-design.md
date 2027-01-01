# Thiết kế Sprint 7: Không gian lớp học kiểu Microsoft Teams

Ngày: 2027-01-01. Thuật ngữ sản phẩm theo `CONTEXT.md`. Trạng thái: **Đã chốt với CEO (32/32 quyết định sản phẩm & kiến trúc qua 5 vòng)**; chưa triển khai code (chờ đóng Sprint 6, tách backlog và duyệt canvas UI).

## 1. Vì sao & Tầm nhìn

Hiện tại mỗi **Lớp** (`Classroom`) chỉ phục vụ việc giao đề và làm bài. Sprint 7 mở rộng lớp học thành không gian học tập và trao đổi trọn vẹn tương tự **Microsoft Teams**: giáo viên, học viên và trợ lý AI trò chuyện tức thì theo lớp, chia sẻ & quản lý tài liệu học tập (PDF, Word, ảnh, MP3), hỗ trợ nhiều giáo viên cùng dạy và phân quyền linh hoạt cho học viên.

## 2. Chia đợt phát hành (Phasing)

- **Sprint 7a (Đợt 1 — Nền tảng lớp học & Cộng tác):**
  1. Nhiều giáo viên trong một lớp (`owner` + `co_teacher`) và phân quyền chi tiết cho học viên.
  2. Bố cục mới của Lớp (4 tab: **Trò chuyện**, **Bài thi & Luyện tập**, **Tài liệu**, **Thành viên & Quyền** + thanh danh sách lớp bên trái kèm số tin chưa đọc).
  3. Hệ thống Chat nhóm lớp tức thì theo *System Design Interview* (Alex Xu, Ch. 12) chạy trên container `chat` async độc lập + Redis, với 1 kênh mặc định `Chung` (`General`), DB sẵn sàng cho đa kênh.
  4. Trợ lý AI cơ bản trong chat nhóm lớp (gọi bằng `@AI` / `@PANXG` hoặc nút "Hỏi AI", stream phản hồi qua WebSocket).
  5. Kho tài liệu lớp (thư mục lồng nhau tối đa 3 cấp + thư mục đọc-chỉ `File từ Chat`, đính kèm file trong chat, xem ảnh/PDF và phát MP3 ngay trên trình duyệt).
- **Sprint 7b (Đợt 2 — Nhắn riêng & Trợ lý AI riêng của lớp):**
  1. Tìm kiếm người dùng trong **cùng lớp** và nhắn riêng 1-1 (DM).
  2. Khung nhắn riêng 1-1 với AI Agent của từng lớp (sẵn cổng `ClassAgentService` để cắm bộ nhớ lớp khi CEO chốt thiết kế bộ nhớ sau).
  3. (Tùy chọn sau đó) Mở nút tạo nhiều kênh trong lớp và Web Push trình duyệt.

## 3. Vai trò, Nhiều giáo viên & Phân quyền lớp

### 3.1. Nhiều giáo viên (Multi-teacher) & ranh giới với module cũ
- Mỗi lớp có **1 Giáo viên chính (`owner`)** và **nhiều Giáo viên cùng dạy (`co_teacher`)**.
- **Cách thêm Co-teacher:** `owner` hoặc `admin` thêm bằng **email của tài khoản giáo viên đã tồn tại** trên hệ thống (không dùng link mời).
- **Ranh giới quyền:**
  - Cả `owner` và `co_teacher` đều giao Đề (`Assignment`), xem bài làm, xem thống kê, chữa bài (viết Nhận xét, gắn Nguyên nhân lỗi), quản lý Kho tài liệu, nhắn & kiểm duyệt Chat lớp, tạo link mời học viên và phân quyền cho học viên.
  - Riêng **lưu trữ lớp (`archive`)** và **thêm/gỡ giáo viên khác** chỉ `owner` hoặc `admin` làm được.
  - **Đề (`Test`) vẫn thuộc riêng giáo viên tạo ra nó**: `co_teacher` không xem/sửa kho Đề gốc của `owner`, chỉ thao tác trên các **Bài giao (`Assignment`)** đã giao vào lớp chung (giữ sạch RLS của `authoring`).

### 3.2. Phân quyền học viên (Delegated Student Permissions)
Giáo viên bật/tắt riêng từng quyền cho từng học viên trong lớp (lưu dạng tập mã quyền trên `class_members`):
1. `files.manage` — tạo/đổi tên/xóa thư mục, tải lên/xóa tài liệu trong Kho tài liệu lớp.
2. `chat.moderate` — ghim tin nhắn, xóa tin nhắn vi phạm của người khác trong chat lớp.
3. `chat.announce` — nhắn tin ngay cả khi lớp bật chế độ "Chỉ giáo viên nhắn".
4. `members.invite` — tạo và xem link mời học viên vào lớp.

## 4. Chống gian lận khi đang thi

Áp dụng nhất quán với luật Hỏi đáp trong `CONTEXT.md`:
- Khi học viên đang có **Lượt làm (`Attempt`)** ở chế độ **Thi (`exam`)** còn giờ (tính cả 30 giây Thời gian ân hạn), **khóa toàn bộ Chat (nhóm, DM, AI) và Kho tài liệu** của học viên đó ở cả REST lẫn WebSocket.
- Khi học viên bắt đầu lượt `exam` ở một tab bất kỳ, `api` phát sự kiện `exam_started` qua Redis Pub/Sub và container `chat` chủ động đóng kết nối WebSocket hiện tại bằng mã đóng `4403`.
- Chế độ **Luyện tập (`practice`)** không bị khóa.

## 5. Kiến trúc hệ thống Chat (Alex Xu, *System Design Interview* Ch. 12)

```mermaid
flowchart LR
  Browser["Trình duyệt (Web + WS)"] --> Caddy["Caddy (HTTPS)"]
  Caddy -->|"/api/chat/*"| Chat["chat:3001 (FastAPI async + WS)"]
  Caddy -->|"/api/*"| Api["api:3000 (FastAPI sync)"]
  Caddy -->|"Presigned GET"| MinIO["MinIO (npa-files)"]
  Chat -->|"psycopg AsyncPool (npa_app + RLS)"| PG["Postgres 17"]
  Api -->|"psycopg Pool (npa_app + RLS)"| PG
  Chat <-->|"Pub/Sub, Presence TTL, Ticket, Rate limit"| Redis["Redis (128MB ephemeral)"]
  Api -->|"Events: exam_started, member_removed, class_archived"| Redis
  Chat --> MinIO
  Api --> MinIO
  Chat -->|"Background async stream"| Gemini["Gemini API"]
```

### 5.1. Tách container & Ranh giới dịch vụ
- **`chat` container (async hoàn toàn: `FastAPI` + `psycopg.AsyncConnectionPool` + `redis.asyncio`)** sở hữu trọn đường `/api/chat/*`: WebSocket `wss://.../api/chat/ws`, REST đọc lịch sử cursor, sửa/xóa/ghim/reaction, đánh dấu đã đọc, upload file đính kèm chat và gọi `@AI` ở background task.
- **`api` container (sync, giữ nguyên 1 tiến trình cho phòng thi)** sở hữu đăng nhập, lớp học, thành viên & phân quyền, bài thi, kho tài liệu; phát sự kiện đồng bộ (`exam_started`, `member_removed`, `class_archived`) sang `chat` qua Redis Pub/Sub.
- **Cách ly lỗi (Fault Isolation):** `api` **không** phụ thuộc cứng vào `chat` hay `redis` (`compose.yml` không đặt `api` depends_on `chat`/`redis`). Nếu `chat` hoặc `redis` gặp sự cố, phòng thi vẫn hoạt động 100%; tab Trò chuyện tự kết nối lại với exponential backoff + jitter (1s → 2s → 4s → tối đa 30s). `smoke.sh` kiểm tra thêm health của `chat` và `redis` khi cập nhật.

### 5.2. Định danh, Thứ tự tin nhắn, Idempotency & Tìm kiếm
- **ID & Thứ tự:** mỗi tin nhắn có khóa chính toàn cục **UUIDv7** và `seq BIGINT` tăng tuần tự **riêng từng kênh** (`UPDATE channels SET last_seq = last_seq + 1 RETURNING last_seq` trong cùng transaction ghi tin).
  - Đếm tin chưa đọc O(1): `channel.last_seq - channel_read.last_read_seq`.
  - Đồng bộ khi reconnect: `after_seq` không bao giờ hụt tin; phân trang lịch sử bằng cursor (`before_seq`, không dùng `OFFSET`).
- **Gửi tin 2 chiều qua WebSocket & Chống gửi trùng:** trình duyệt gửi tin văn bản qua WebSocket kèm `client_msg_id` (UUID). Server bảo đảm idempotency bằng `UNIQUE (channel_id, sender_id, client_msg_id)` và trả `ack` chứa `message_id`, `seq` thật. Tin có file đính kèm thì upload qua `POST /api/chat/channels/{id}/attachments` trước để lấy `attachment_ids`, rồi gửi qua WebSocket kèm `client_msg_id`.
- **Lưu trữ & Tìm kiếm:** bảng `messages` trên Postgres 17 có index `(channel_id, seq DESC)` và cột `tsvector` (`GIN` index) phục vụ tìm kiếm tin nhắn trong lớp (chưa cần partition sớm).
- **Đa kênh:** bảng `channels` gắn theo `class_id` ngay từ đầu; Đợt 1 tự tạo và hiển thị 1 kênh mặc định `Chung` (`General`).

### 5.3. Xác thực WebSocket, Presence, Redis & Bảo mật
- **Chống CSWSH:** kiểm tra chặt header `Origin == PUBLIC_URL` + cấp **short-lived single-use WS ticket** (`POST /api/chat/ws-ticket`, sống 30 giây trên Redis, hủy ngay sau khi mở WS).
- **Presence & Typing:** heartbeat 30 giây, lưu Online/Offline bằng **Redis TTL 60 giây**; sự kiện "đang nhập..." (`typing`) phát nhẹ qua WebSocket/Redis, không ghi Postgres.
- **Redis không lưu ổ đĩa (ephemeral):** chạy với `--save "" --appendonly no --maxmemory 128mb --maxmemory-policy allkeys-lru`, không cần đưa vào `backup.sh`. Postgres là nguồn sự thật duy nhất cho tin nhắn.
- **Row-Level Security (RLS):** toàn bộ bảng mới (`class_teachers`, `channels`, `messages`, `message_attachments`, `message_reactions`, `channel_reads`, `class_folders`, `class_files`) đều bật RLS. Container `chat` kết nối bằng role ít quyền `npa_app` và luôn đặt `app.user_id` trong transaction.
- **Chống XSS & Spam:** tin nhắn lưu plain text (render Markdown cơ bản an toàn, **không bao giờ render raw HTML**); giới hạn tốc độ gửi tin trên Redis (10 tin / 10 giây / người).

### 5.4. Tính năng tin nhắn & kiểm duyệt (Đợt 1)
- Dòng chat liền mạch: văn bản, đính kèm tối đa **5 file/tin nhắn**, trả lời trích dẫn (**Reply**), sửa/xóa tin nhắn của chính mình, **ghim tin nhắn (Pin)**, cảm xúc cơ bản (`👍 ❤️ 😂 🙏 🔥`), và chế độ **"Chỉ giáo viên nhắn" (Mute chat)**.

## 6. Trợ lý AI trong lớp (Giai đoạn 1 — API chatbot cơ bản)

- Dùng lại **Gemini (`gemini-3.5-flash-lite`)**, bật/tắt bằng **công tắc môi trường riêng** (độc lập với `AI_EXPLANATIONS`).
- **Trong Chat nhóm lớp (Đợt 1):** AI chỉ trả lời khi được gọi (`@AI` / `@PANXG` hoặc nút "Hỏi AI"), gửi kèm **10–15 tin nhắn gần nhất của kênh** làm ngữ cảnh (tuyệt đối không gửi đề thi hay bảng đáp án). Chạy ở background async task: phát ngay sự kiện `ai_thinking`, stream các chunk tạm qua WebSocket để học viên thấy chữ chạy tức thì, và khi xong mới **ghi 1 tin nhắn hoàn chỉnh vào Postgres (có `seq`)** rồi broadcast `message.created` kèm nhãn `AI`. Giới hạn tần suất: **20 lượt/giờ/lớp**, **5 lượt/giờ/học viên**.
- **Trong DM với AI Agent của lớp (Đợt 2):** mỗi lớp có 1 khung chat 1-1 riêng tư giữa từng người dùng với AI Agent của lớp đó (tách biệt với Hỏi đáp từng câu thi). Tách riêng tầng `ClassAgentService` để sau này cắm **bộ nhớ lớp** do CEO thiết kế mà không sửa DB chat hay giao diện.

## 7. Kho tài liệu lớp & Luồng file (MinIO)

- **Cấu trúc:** cây thư mục lồng nhau **tối đa 3 cấp**; mọi file gửi trong Chat được ghi chung vào bảng `class_files` và tự động hiện trong thư mục hệ thống đọc-chỉ **`File từ Chat`** ở tab Tài liệu.
- **Upload an toàn:** đi qua FastAPI streaming ra file tạm → kiểm tra **magic bytes thực** (chỉ cho phép PDF, DOCX, PNG, JPEG, WebP, MP3; chặn tuyệt đối `.svg`, `.html`, `.js`, `.exe` kể cả khi đổi đuôi) → kiểm tra giới hạn **25 MB/file** và hạn mức **2 GB/lớp** (Admin chỉnh được) → đẩy lên MinIO.
- **Download & Xem/nghe trực tiếp:** dùng **presigned GET URL ngắn hạn** (15 phút cho ảnh/PDF, 60 phút cho MP3 hỗ trợ tua `HTTP Range`); xem ảnh lightbox, xem PDF và phát `<audio>` MP3 ngay trên trình duyệt; file `.docx` luôn ép `Content-Disposition: attachment` (tải về).
- **Dọn dẹp:** tự xóa object trên MinIO khi tài liệu hoặc tin nhắn đính kèm bị xóa hẳn.

## 8. Vòng đời thành viên, Lưu trữ lớp & Quy tắc DM (Đợt 2)

- **Rời lớp / bị gỡ khỏi lớp:** `api` phát `member_removed` qua Redis; mất quyền xem Chat và Tài liệu ngay (WS kênh đó bị ngắt), nhưng tin nhắn & file đã gửi trước đó vẫn giữ lại để không đứt mạch lớp.
- **Lớp bị lưu trữ (`archived`):** Chat và Kho tài liệu chuyển sang **chỉ đọc (read-only)** — xem lại lịch sử và tải tài liệu được, không gửi tin hay tải file mới.
- **Tìm người dùng & DM (Đợt 2):**
  - Học viên chỉ tìm và nhắn riêng 1-1 được với người **cùng lớp** (cả giáo viên lẫn học viên khác).
  - Có nút **tắt thông báo** và **chặn học viên khác** (không chặn được giáo viên của mình).
  - Nếu hai người không còn học chung lớp nào nữa, khung DM cũ tự chuyển sang **chỉ đọc**.

## 9. Trình tự triển khai sau khi đóng Sprint 6

1. Chạy `/sprint-plan` chia nhỏ **Sprint 7a** thành các issue độc lập theo lát mỏng:
   - Multi-teacher (`class_teachers`) + 4 quyền học viên + RLS.
   - Kho tài liệu lớp (thư mục 3 cấp, streaming upload kiểm magic bytes, hạn mức 2 GB/lớp, presigned GET + trình phát MP3/PDF/ảnh).
   - Hạ tầng `redis` + container `chat` async (Caddy routing, WS ticket, heartbeat presence, typing, Postgres RLS, `seq` + `client_msg_id` idempotency, cursor sync, sự kiện `exam_started` / `member_removed`).
   - Canvas UI (`needs-design`) + giao diện Class Hub 4 tab + Chat nhóm lớp + File từ Chat.
   - Trợ lý AI `@AI` streaming trong chat lớp + rate limit.
2. Duyệt 1 vòng canvas UI trước khi code giao diện.
3. Chốt thiết kế bộ nhớ AI Agent cùng CEO trước khi vào **Sprint 7b**.
