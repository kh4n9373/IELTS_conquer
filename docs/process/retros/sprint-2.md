# Retro Sprint 2

Hạn 2026-12-31, đóng 2026-12-24.

## Mục tiêu: đạt

- (1) Chấm điểm là thư viện thuần, code thi và chấm không import phần AI, CI chặn được: PR #110, #112.
- (2) Bài giao, Lượt làm và chữa bài nằm trong `delivery` và `review`, API không còn chứa SQL: PR #114, #131, #134.
- (3) API, dữ liệu và điểm số không đổi: Reviewer chạy cùng dữ liệu qua code cũ và mới ở PR #112, #131, #134, kết quả khớp. Không assertion cũ nào bị sửa.
- (4) e2e trên bản được merge cuối (PR #134) ngày 2026-12-24: 42 qua, 1 bỏ qua, 0 lỗi.

## Trôi

- Viết test chốt hành vi trên code cũ trước, rồi mới chuyển code. Mọi PR được duyệt ngay vòng 1.
- So sánh code cũ và mới chạy song song cho bằng chứng mạnh hơn đọc code.
- Sửa góp ý của Reviewer ngay ở PR mẫu (#114), nên các PR sau chép lại được luôn.

## Vướng

- Tiêu chí "người lạ không gây thay đổi nào" của #105 khác với hành vi hiện nay, nên phải gỡ một commit khỏi PR #131 và tách sang #132.
- Độ phủ test không thấy điều kiện nằm trong SQL; phải thử bỏ từng điều kiện bằng tay (#116).
- Test bị dừng giữa chừng để sót database `npa_test_*`, trên máy đã có khoảng 395 cái.
- e2e vẫn chưa chạy trong CI, phải chạy tay ở từng PR.

## Sửa quy trình (đề xuất, chờ CEO duyệt)

1. Spec refactor không được có tiêu chí khác hành vi hiện nay. Muốn đổi hành vi thì mở issue riêng.
2. Bộ test tự dọn database `npa_test_*` cũ khi bắt đầu chạy.
3. Còn chờ từ Sprint 1: AC cho lúc mất câu trả lời và thao tác cùng lúc; cho e2e chạy trong CI.
