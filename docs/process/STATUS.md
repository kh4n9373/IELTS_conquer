# Tiến độ theo mốc

Mốc lấy từ `BA/MVP_PLAN.md` mục 3. Cập nhật mỗi lần đóng Sprint (`/sprint-close`).

| Mốc | Nội dung | Trạng thái | Sprint / PR |
|---|---|---|---|
| M0 | Đề, đáp án, quy tắc biến thể, bảng band | Xong, còn thiếu thời gian làm thủ công một bài (PO đo) | Trước quy trình |
| M1 | Đăng nhập, lớp, mời học viên | Xong | Trước quy trình |
| M2 | Upload PDF, cấu trúc, đáp án, quét, duyệt, publish | Xong. Đề scan đọc trên máy bằng MinerU | Trước quy trình; Sprint 5: PR #235, #240, #248, #256, #262, #264, #268 |
| M3 | Giao bài, phòng thi, chấm, kết quả (S1–S5, S11, S13, S14) | Xong | Trước quy trình |
| M4 | Giáo viên chữa bài, nguyên nhân lỗi, thống kê (S6, S7, S12, S15) | Xong | Sprint 0: PR #9; Sprint 1: PR #82, #85, #91, #94 |
| M5 | AI giải thích, hỏi đáp (cổng AI, S8–S10) | Một phần: có giải thích AI, trang Chi tiết và chat chung với LLM thật. Hỏi đáp trên trang Kết quả đã nối AI thật nhưng mặc định tắt; S8–S10 đã kiểm với AI thật trên đề tự nghĩ ra; có trang chấm cổng AI, CEO chưa chấm trên đề thật | Trước quy trình; Sprint 0: PR #58, #64; Sprint 1: PR #75, #76, #78, #79; Sprint 4: PR #176, #182, #185, #191, #195, #197, #200, #201, #205, #210, #230; Sprint 5: PR #245 |
| M6 | Chạy bài thi thật tiếp theo có AI | Sẵn sàng mở đợt đầu không AI (Sprint 6 xong: `panxg.io.vn` HTTPS, tự cập nhật, sao lưu/khôi phục, tổng duyệt `#278` đạt 100%, CEO chốt 5 mục "Trước khi mở"). Phần mở AI chờ chấm cổng AI | Sprint 6: PR #305, #315, #321, #322, #336, #343, #346, #348, #357, #361, #368, #369, #372, #373, #374 |

"Trước quy trình": làm trước Sprint 0, commit thẳng `main`, chưa qua Reviewer.

Màn học viên Analysis, Practice, tab Tự luyện và Revision của Exam, Project của Chatbot và một phần Trang chủ dùng dữ liệu mẫu (PR #29, #33, #35, #37) đã gỡ ở #277; Git còn giữ ở `0c885c0`.

Sprint 4 còn sửa lỗi có sẵn của M3: chấm sai câu chọn từ danh sách (PR #214, #218), mất câu trả lời (PR #224), nút Nộp bài bị che (PR #228).

Sprint 5 còn chặn link đặt mật khẩu vào log khi chạy production (PR #252).

Test e2e trên trình duyệt xanh ngày 2026-12-29 (chưa chạy trong CI).

Refactor backend (`docs/plans/2026-12-24-backend-ddd-refactor.md`) xong cả 11 bước: Sprint 2 làm bước 1–5 (PR #110, #112, #114, #131, #134), Sprint 3 làm bước 6–11 (#119–#128). Trong thời gian đó M5 và M6 lùi lại; Sprint 4 đã làm tiếp M5. Sprint 5 lo phần đáp án và dữ liệu an toàn trước khi có học viên thật.
