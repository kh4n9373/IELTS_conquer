# Retro Sprint 3

Không đặt hạn, đóng 2026-12-24.

## Mục tiêu: đạt

- Soạn đề, Bảng đáp án, OCR, phần AI, tài khoản và lớp đã chuyển sang cấu trúc mới: PR #139, #141, #144, #152, #155, #160, #163, #166, #168.
- Khung cũ đã xóa hết, danh sách miễn trừ rỗng, tài liệu khớp code: PR #169.
- Hành vi không đổi: Reviewer chạy cùng dữ liệu qua code cũ và mới ở từng PR; 74 API giữ nguyên đường dẫn, quyền và giới hạn.
- Sửa thêm ba lỗi có sẵn: hai PDF đọc cùng lúc làm sập server (PR #148), token Google lọt vào log (PR #158), mã mời của giáo viên bị khóa vẫn dùng được (PR #171).
- e2e trên bản được merge cuối (PR #171) ngày 2026-12-24: 42 qua, 1 bỏ qua, 0 lỗi.

## Trôi

- CEO giao quyền merge cho đợt này, nên các bước nối tiếp nhau không phải chờ.
- So code cũ với code mới tìm ra lỗi có sẵn mà test thường không thấy (#145, #150, #165).
- Chia test thành 4 nhóm chạy song song, cả bộ hơn 2000 test xong trong khoảng một phút.

## Vướng

- PR #139 phải review hai vòng vì thiếu một test chốt hành vi.
- Test để sót database `npa_test_*` trên máy; đã xóa 422 cái, sau đó lại có khoảng 140 cái mới.
- `test_page_trees[no-pages]` lỗi khi các file test chạy theo thứ tự khác (#149), nên chạy theo nhóm hay báo đỏ.
- e2e vẫn chưa chạy trong CI.
- Chưa có lần kiểm nào với AI thật sau khi chuyển phần chat và lời giải thích.

## Sửa quy trình (đề xuất, chờ CEO duyệt)

1. Sửa #149 sớm, để chạy test theo nhóm không còn báo đỏ sai.
2. Còn chờ: bộ test tự dọn database cũ; e2e chạy trong CI; AC cho lúc mất câu trả lời và thao tác cùng lúc.
