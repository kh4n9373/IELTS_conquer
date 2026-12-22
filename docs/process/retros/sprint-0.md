# Retro Sprint 0

Hạn 2026-12-20, đóng 2026-12-22.

## Mục tiêu: đạt

"PR S12/S7/S15 đi trọn vòng issue → Builder → Reviewer → Preview → CEO merge": PR #9 đã merge ngày 2026-12-15. Cả 5 issue của milestone (#1, #2, #3, #5, #7) đã đóng.

## Trôi

- CI, bảo vệ `main`, quy tắc tiêu đề PR/issue và mục Rủi ro khi merge đã chạy (#4, #17, #19, #21).
- Ngoài kế hoạch: khung app học viên, Analysis, Practice, Exam, Chatbot (#29, #33, #35, #37, #40, #43) và chat với LLM thật (#58, #64).
- AC cuối của #7 đạt khi thử ở phiên mới: researcher có sẵn skill `research`.

## Vướng

- e2e đỏ: 13 failed, 9 errors, 1 skipped (#65). Các lỗi thấy được là do test cũ hơn giao diện: bước thiết lập hồ sơ có từ 2026-11-26 mà test chưa đi qua. Test dừng sớm nên phần sau của luồng thi chưa được kiểm trên trình duyệt. CI không chạy e2e nên không ai biết.
- Các màn học viên làm trong đợt này không nằm trong milestone nào, nên nhìn milestone không thấy khối lượng thật.
- Phần lớn các màn đó còn dùng dữ liệu mẫu; tiêu chí còn thiếu của M4 (S6, giáo viên chữa bài) chưa bắt đầu.
- `STATUS.md` không được cập nhật khi merge nên lệch so với code.
- `/api/chat` không chặn học viên đang làm bài (trái S10); chỉ phát hiện khi rà code lúc đóng Sprint.

## Sửa quy trình (đề xuất, chờ CEO duyệt)

1. Sửa e2e (#65), rồi cho chạy trong CI.
2. Việc thêm giữa Sprint mà CEO đồng ý làm ngay thì gắn vào milestone đang mở.
3. Spec của tính năng AI phải có AC cho lúc học viên đang làm bài (S10).
