# Retro Sprint 4

Không đặt hạn, đóng 2026-12-27.

## Mục tiêu: đạt phần code, chưa bật cho học viên

- Học viên hỏi AI thật ngay trên trang Kết quả đã Công bố: PR #176, #182, #185. Mặc định tắt (`AI_REVIEW_CHAT`).
- S8, S9, S10 có test tự động và đã kiểm với AI thật trên đề tự nghĩ ra: PR #191, #210.
- Câu trả lời có trích dẫn sai hoặc có band bị giữ lại, AI được hỏi lại một lần: PR #197.
- CEO có trang chấm Lời giải thích cho cổng AI: PR #201, #205. Chưa chấm trên đề thật.
- e2e trên bản được merge cuối (PR #230) ngày 2026-12-27: 73 qua, 1 bỏ qua, 0 lỗi.

Đo với AI thật (PR #210, một đề tự nghĩ ra, phần lớn mỗi câu hỏi một lần):

| | Groq | Gemini |
|---|---|---|
| Lượt kịch bản đạt | 16/18 | 18/18 |
| Câu hỏi thường có trả lời | 27/30 | 30/30 |
| Trả lời có band, trái đáp án hoặc bịa trích dẫn | 0 | 0 |
| Lời giải thích giữ được mỗi lần, trên 20 câu | 18, 14, 1 | 20 cả 4 lần |

Sau đó PR #230 sửa hai lỗi của Groq (bị cắt giữa chừng, câu đúng bị giữ vì dấu gạch nối). Chưa đo lại cả bộ. Cả Sprint gọi AI thật 482 lần.

## Lỗi có sẵn trên `main`, đã sửa thêm

- Chấm sai câu chọn từ danh sách khi đáp án chỉ ghi ký hiệu như `iv` hoặc `A`: PR #214, #218. Bài đã nộp không tự chấm lại, giáo viên phải sửa một đáp án của Đề.
- Một câu bị từ chối làm mọi câu sau không được lưu: PR #224.
- Ô nhập chữ che nút Nộp bài: PR #228.

## Trôi

- CEO giao quyền tự làm và merge, các bước không phải chờ.
- Đo với AI thật tìm ra lỗi mà AI giả lập không cho thấy: trả lời nhiều phần, bị cắt, dấu gạch lạ.
- Reviewer thử phá bằng dữ liệu tự sinh, chặn được một chỗ lọt band ngay trước khi merge PR #230.

## Vướng

- Lỗi chấm sai chỉ lộ ra khi soi dữ liệu đề giả. Test cũ (`test_m2`) dùng đúng kiểu đề bị lỗi mà vẫn xanh, vì không nộp bài và xem điểm.
- Bộ lọc band sửa nhiều vòng: mỗi cách viết mới lại lọt hoặc giữ nhầm. Còn các ca nhỏ ở #188, #193, #198, #207, #231.
- Khóa Groq miễn phí chỉ được gọi 100 lần một ngày, nên đo chậm.
- e2e và test giao diện chưa chạy trong CI. Tài khoản GitHub trên máy thiếu quyền `workflow` để thêm (#226).

## Sửa quy trình (đề xuất, chờ CEO duyệt)

1. Mỗi dạng câu hỏi có ít nhất một test đi trọn: xuất bản, chọn đáp án đúng, nộp, xem điểm.
2. Chạy test giao diện và e2e trong CI, sau khi CEO cấp quyền `workflow`.
3. Đo lại với AI thật trước mỗi lần bật tính năng AI cho học viên.
4. Còn chờ từ Sprint trước: sửa #149, bộ test tự dọn database cũ.
