# Tiến độ theo mốc

Mốc lấy từ `BA/MVP_PLAN.md` mục 3. Cập nhật mỗi lần đóng Sprint (`/sprint-close`).

| Mốc | Nội dung | Trạng thái | Sprint / PR |
|---|---|---|---|
| M0 | Đề, đáp án, quy tắc biến thể, bảng band | Xong, còn thiếu thời gian làm thủ công một bài (PO đo) | Trước quy trình |
| M1 | Đăng nhập, lớp, mời học viên | Xong | Trước quy trình |
| M2 | Upload PDF, cấu trúc, đáp án, quét, duyệt, publish | Xong | Trước quy trình |
| M3 | Giao bài, phòng thi, chấm, kết quả (S1–S5, S11, S13, S14) | Xong | Trước quy trình |
| M4 | Giáo viên chữa bài, nguyên nhân lỗi, thống kê (S6, S7, S12, S15) | Xong | Sprint 0: PR #9; Sprint 1: PR #82, #85, #91, #94 |
| M5 | AI giải thích, hỏi đáp (cổng AI, S8–S10) | Một phần: có giải thích AI, trang Chi tiết và chat chung với LLM thật. Hỏi đáp trên trang Kết quả đã nối AI thật nhưng mặc định tắt; chưa có ghi nhận đã qua cổng AI | Trước quy trình; Sprint 0: PR #58, #64; Sprint 1: PR #75, #76, #78, #79 |
| M6 | Chạy bài thi thật tiếp theo có AI | Chưa bắt đầu | |

"Trước quy trình": làm trước Sprint 0, commit thẳng `main`, chưa qua Reviewer.

Màn học viên Analysis, Practice, tab Tự luyện và Revision của Exam, và một phần Trang chủ đã có giao diện nhưng còn dùng dữ liệu mẫu (PR #29, #33, #35, #37).

Test e2e trên trình duyệt xanh ngày 2026-12-24 (chưa chạy trong CI).

Refactor backend (`docs/plans/2026-12-24-backend-ddd-refactor.md`) xong cả 11 bước: Sprint 2 làm bước 1–5 (PR #110, #112, #114, #131, #134), Sprint 3 làm bước 6–11 (#119–#128). Trong thời gian đó M5 và M6 lùi lại; Sprint 4 làm tiếp M5.
