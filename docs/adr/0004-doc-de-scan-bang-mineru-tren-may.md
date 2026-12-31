# Đọc chữ đề scan bằng MinerU trên máy, trong tiến trình riêng

File đề và đáp án không có lớp chữ được đọc bằng MinerU ngay trên máy chạy worker, thay cho dịch vụ PaddleOCR. File đề không rời khỏi máy để OCR, không tốn tiền theo lượt và không phụ thuộc hàng đợi của bên ngoài. Đổi lại, máy chạy worker cần khoảng 6 GB bộ nhớ trống, 3 GB đĩa, và đọc chậm hơn: khoảng 4 phút cho đề 15 trang.

MinerU có môi trường Python riêng ở `DEV/ocr/` và chạy một tiến trình cho mỗi file. Nạp thẳng vào worker thì nhanh hơn vài giây mỗi file, nhưng kéo torch vào phụ thuộc của API, và một lần hết bộ nhớ sẽ làm chết cả phần viết Lời giải thích.

Từ issue #243, MinerU là bộ đọc duy nhất: PaddleOCR và cài đặt `OCR_ENGINE` đã bỏ. Từ issue #358, worker trên máy chưa cài MinerU vẫn chạy, chỉ đọc PDF có lớp chữ và để bản scan nằm chờ ([ADR 0006](0006-may-chu-tu-doc-pdf-co-lop-chu.md)).

## Hệ quả

- Phiên bản MinerU và mã băm của model được ghim. Nâng cấp phải chạy lại test `-m mineru`, vì phần đọc chữ trong hình dùng lớp nội bộ của MinerU.
- Chỉ dùng bản `standard`. Bản `basic` đọc sai ký hiệu và đáp án.
- Phần chữ của đề vẫn gửi cho Gemini. Quyết định này không đổi việc đó.
- Xem lại khi worker chuyển sang máy chủ không có GPU, hoặc khi nhiều giáo viên cùng tải đề.
