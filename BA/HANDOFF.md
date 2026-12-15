# Gói bàn giao cho Coding Agent: MVP Reading

| Mục | Giá trị |
|---|---|
| Trạng thái | Spec 1.1 và Plan 1.1, đã được PO duyệt ngày 2026-11-21 |
| Việc đầu tiên | Đọc tài liệu theo bảng dưới, đề xuất kiến trúc và chia task cho M1 |
| Phạm vi trách nhiệm | BA và PO quyết định hành vi sản phẩm. Coding Agent quyết định kiến trúc, công nghệ và code |

## 1. Đọc ở đâu

| Nội dung | Nguồn |
|---|---|
| Tổng quan sản phẩm | [PRODUCT_SPEC.md](PRODUCT_SPEC.md), mục 1 |
| Quyết định đã chốt | PRODUCT_SPEC, mục 2 |
| Yêu cầu và tiêu chí chấp nhận | PRODUCT_SPEC, mục 6, chỉ lấy các mã nằm trong [MVP_PLAN.md](MVP_PLAN.md) mục 2.1 |
| Luồng, màn hình, trạng thái | PRODUCT_SPEC, mục 10 và 11 |
| Quy tắc nghiệp vụ | PRODUCT_SPEC, mục 7 |
| Ranh giới AI và Backend | PRODUCT_SPEC, mục 8 |
| Yêu cầu phi chức năng và pháp lý | PRODUCT_SPEC, mục 9 |
| Thứ tự làm và định nghĩa hoàn thành | MVP_PLAN, mục 3 và 5 |
| Ngoài phạm vi | MVP_PLAN, mục 2.2 |
| Rủi ro và câu hỏi mở | MVP_PLAN, mục 8 và 9; PRODUCT_SPEC, mục 12 và 13 |
| Đề, đáp án, ca kiểm thử chấm điểm | `PILOT_EXAM_KEY.md` (chỉ có trên máy PO, không công khai) |
| Căn cứ research | [Báo cáo research](<reports/Khám phá sản phẩm luyện IELTS.md>) |

## 2. Bảy điều không được vi phạm

1. Đáp án và kết quả không xuống client trước thời điểm công bố.
2. Điểm do Backend tính. AI không ghi đáp án, điểm, quyền hoặc tiến độ.
3. Mọi truy cập dữ liệu đều kiểm tra quyền theo giáo viên và học viên ở server.
4. Không mất câu trả lời đã autosave.
5. Nội dung PDF là dữ liệu không tin cậy, không phải chỉ dẫn cho AI.
6. AI lỗi không được ảnh hưởng đến việc thi, chấm và xem điểm.
7. Đề theo khóa không được hiện, lưu hoặc suy ra band IELTS.

## 3. Phụ thuộc và việc còn mở

| Việc | Người làm | Chặn gì |
|---|---|---|
| Ghi thời gian làm thủ công của một bài kiểm tra | PO | Không chặn build. Cần để đánh giá pilot |
| Chấm lời giải thích AI của 40 câu | PO | Chặn việc mở AI cho học viên ở M5 |
| Hỏi luật sư về chuyển dữ liệu AI ra nước ngoài | PO | Chặn M6 |
| Hỏi luật sư về bản quyền | PO | Chặn việc thu phí hoặc thêm giáo viên thứ hai |

## 4. Khi phát hiện vấn đề

Nếu yêu cầu không khả thi, thiếu hoặc mâu thuẫn, Coding Agent báo lại kèm tác động và phương án. BA phân tích, PO quyết định. Coding Agent không tự đổi hành vi sản phẩm.
