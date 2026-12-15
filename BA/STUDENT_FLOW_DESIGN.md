# Thiết kế luồng màn hình học viên

| Mục | Giá trị |
|---|---|
| Phiên bản | 0.1 |
| Ngày | 2026-11-22 |
| Trạng thái | DRAFT, chờ PO duyệt |
| Người đọc | Product Owner (PO), người dựng canvas, Coding Agent |
| Căn cứ | Sơ đồ luồng của PO, [PRODUCT_SPEC.md](PRODUCT_SPEC.md), [MVP_PLAN.md](MVP_PLAN.md) |

## 1. Mục đích

PO muốn thấy trọn hành trình của học viên trong sản phẩm đích, với 4 chức năng: Chatbot, Practice, Exam và Analysis.

Tài liệu này là **thiết kế đích**. Nó không mở rộng phạm vi MVP. Code vẫn đi theo lộ trình Reading trước trong MVP_PLAN, phần chưa làm hiện "Sắp có".

**Mục tiêu**
- PO bấm thử được toàn bộ luồng học viên trên canvas và xác nhận đúng ý.
- Mỗi khu vực có vai trò riêng, không trùng nhau.
- Thiết kế không vi phạm các quy tắc về đáp án, điểm, band và AI đã duyệt.

**Không làm trong đợt này**
- Không viết code giao diện hoặc backend.
- Không thiết kế màn giáo viên để mở đề hoặc chia sẻ tài liệu.
- Không vẽ màn làm bài chi tiết cho Listening, Writing và Speaking.
- Không đổi màn Tham gia lớp. Cổng tuổi đang chờ PO quyết định.

**Thiết kế bị xem là thất bại nếu**
- Học viên lấy được đáp án hoặc nhờ AI trong lúc thi.
- Giao diện gộp điểm thi với điểm luyện tập, hoặc hiện band cho đề theo khóa.
- Người xem hiểu nhầm phần "Sắp có" là đã dùng được.

## 2. Quyết định của PO

| ID | Quyết định |
|---|---|
| SF-01 | Sơ đồ là thiết kế đích, triển khai dần |
| SF-02 | Exam có hai nhóm đề: "Được giao" và "Tự luyện" (đề giáo viên chủ động mở cho lớp) |
| SF-03 | Project của Chatbot lấy nguồn từ tài liệu cá nhân, tài liệu giáo viên chia sẻ và bài đã nộp |
| SF-04 | Practice đặt bài tập ở giữa, agent của kỹ năng ở panel bên phải |
| SF-05 | Dựng prototype bấm được toàn luồng trên canvas hiện tại |

## 3. Đề xuất của BA, PO có thể sửa

| ID | Đề xuất | Lý do |
|---|---|---|
| SF-06 | "The main app" là Trang chủ: việc hôm nay, streak, bài được giao, lối vào 4 khu vực | Khớp sitemap hiện có |
| SF-07 | Analysis là khu vực thứ 4 trong điều hướng chính | Sơ đồ chưa nối ô này |
| SF-08 | Revision xem từng bài, Analysis xem tổng hợp | Tránh hai nơi hiển thị cùng một nội dung |
| SF-09 | Bài "Được giao" và "Tự luyện" đều được lưu nhưng hiển thị tách riêng, không gộp điểm | BR-13 |
| SF-10 | Exam Tự luyện là đề đầy đủ, có giờ, khóa AI đến khi nộp. Practice là bài ngắn có agent đi cùng | Phân biệt rõ hai khu vực |
| SF-11 | Trong Practice, agent gợi ý trước, chỉ giải thích đầy đủ sau khi học viên đã trả lời | Giữ giá trị luyện tập |
| SF-12 | Landing là trang giới thiệu ngắn có nút Đăng nhập. Học viên mới vẫn vào bằng link mời | Pilot dùng lời mời |
| SF-13 | Bài Practice do giáo viên mở cho lớp. AI chưa tự sinh bài | Chưa có bước kiểm duyệt chất lượng |

## 4. Bản đồ màn hình

```
Chưa đăng nhập → Landing → Đăng nhập ─┐
Đã đăng nhập ─────────────────────────┴→ Trang chủ
├─ Chatbot   Danh sách Project → Không gian Project
├─ Practice  Chọn kỹ năng → Chọn dạng bài → Làm bài + agent
├─ Exam      Được giao / Tự luyện / Revision → Phòng thi → Kết quả + chat chữa bài
└─ Analysis  Tiến độ tổng hợp
```

Điều hướng chính sau đăng nhập: **Trang chủ · Chatbot · Practice · Exam · Analysis**, cùng tên học viên, Cài đặt và Đăng xuất. Trên điện thoại, điều hướng phải xuống dòng hoặc thu gọn, không tràn ngang.

## 5. Nội dung từng màn

| # | Màn | Nội dung chính | Quy tắc phải giữ |
|---|---|---|---|
| 1 | Landing | Giá trị sản phẩm, 4 chức năng, nút Đăng nhập | Không hứa kết quả thi, không dùng số liệu tự nghĩ ra |
| 2 | Đăng nhập | Dùng lại màn đã có | Không đổi hành vi |
| 3 | Trang chủ | Việc hôm nay, bài được giao gần nhất, streak, lối vào 4 khu vực | Streak hiện "Sắp có" |
| 4 | Danh sách Project | Thẻ Project, tạo Project mới | Chỉ chủ sở hữu thấy |
| 5 | Không gian Project | Cột nguồn có ô chọn, khung chat có trích dẫn, danh sách phiên chat | Không có nguồn thì nói rõ. Đề chưa nộp không chọn được |
| 6 | Practice: chọn kỹ năng | 4 kỹ năng. Reading mở, các kỹ năng khác "Sắp có" | Phân biệt rõ trạng thái |
| 7 | Practice: dạng bài | Nhóm dạng câu Reading: Matching, Completion, Multiple Choice, True/False/Not Given | Theo BR-18 |
| 8 | Practice: làm bài | Đoạn văn và câu hỏi ở giữa, agent bên phải, nút Kiểm tra | SF-11, có nhãn AI |
| 9 | Exam | Ba tab: Được giao, Tự luyện, Revision | Nêu rõ bài nào tính vào tiến độ chính |
| 10 | Phòng thi | PDF bên trái, khung đáp án bên phải, đồng hồ, trạng thái đã lưu | Không có AI, không có đáp án trước khi nộp. Máy tính là thiết bị chuẩn |
| 11 | Kết quả và chữa bài | Điểm, câu đúng sai, nhận xét giáo viên, chat với agent | Đề theo khóa không có band. Nhận xét giáo viên ưu tiên hơn AI |
| 12 | Analysis | Xu hướng, radar 4 kỹ năng, dạng câu, tiến độ theo Unit | Xem mục 6 |

## 6. Quy tắc riêng cho Analysis

- Kỹ năng chưa có dữ liệu hiện "chưa đủ dữ liệu", không vẽ thành 0 (PRG-01).
- Luôn hiện số thực x/y và mức tin cậy theo số câu (BR-09).
- Không kết luận xu hướng khi chưa đủ 3 bài tương đương (BR-08).
- Không trộn Thi với Luyện tập trong cùng một chỉ số band (BR-13).
- Không vẽ đề IELTS chuẩn và đề theo khóa trên cùng một đường điểm (PRG-14).
- Đề theo khóa chỉ hiện điểm, tỷ lệ đúng và tiến độ theo Unit (BR-17).

## 7. Trạng thái cần thể hiện trên prototype

- **Sắp có:** thấy được vị trí và mục đích, không bấm vào luồng giả.
- **Chưa đồng ý dùng AI:** khu vực chat giải thích lý do và dẫn tới Cài đặt.
- **Chưa có dữ liệu:** có câu hướng dẫn bước tiếp theo.
- **AI lỗi:** điểm và bài làm vẫn xem được bình thường.

## 8. Cách dựng

| Cách | Đánh đổi | Kết quả |
|---|---|---|
| Prototype bấm được toàn luồng | Dựng lâu hơn, nhưng PO kiểm tra được hành trình thật | **PO chọn** |
| Wireframe trước, giao diện sau | Sửa cấu trúc nhanh, nhưng thêm một vòng duyệt | Không chọn |
| Làm và duyệt từng khu vực | Kiểm soát kỹ, nhưng cuối cùng mới thấy toàn cảnh | Không chọn |

- Thêm một trang "Luồng học viên" vào canvas [NPA English UI](https://claude.ai/artifact/QbpZWNjxtGYtpuBj9zdoX9). Không sửa hoặc xóa các artboard đang có.
- Dùng đúng style của canvas hiện tại.
- Dữ liệu mẫu chỉ để minh họa và phải tuân thủ các quy tắc ở mục 5 và 6.

## 9. Việc sau khi PO duyệt canvas

1. Cập nhật PRODUCT_SPEC với Project, nguồn của Project, nhóm đề Tự luyện và quy tắc agent trong Practice.
2. Sửa nguồn của A-04 sau khi PO chốt cổng tuổi.
3. Coding Agent lập kế hoạch code theo các mốc của MVP_PLAN. Trong MVP chỉ làm phần Reading đã có trong phạm vi.
