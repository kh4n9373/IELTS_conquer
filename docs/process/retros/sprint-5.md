# Retro Sprint 5

Không đặt hạn, đóng 2026-12-29.

## Mục tiêu: đạt

- Lưu bước Câu hỏi không còn biến đáp án chưa duyệt thành đã duyệt (#227): PR #235.
- Trắc nghiệm có đáp án ngoài danh sách không xuất bản được (#217): PR #240.
- Có lệnh bắt AI viết lại một Lời giải thích sai (#204): PR #245.
- Link đặt mật khẩu không vào log khi chạy production (#159): PR #252.
- Không còn lần đọc chữ nào phải trả tiền, nên không thể trả hai lần (#165): PR #268.
- e2e trên `main` sau PR #268 ngày 2026-12-29: 120 qua, 1 bỏ qua, 0 lỗi.

## Làm thêm, CEO đã duyệt

- Đề scan được đọc ngay trên máy bằng MinerU, bỏ hẳn PaddleOCR (#234, #239, #243): PR #248, #268. CEO đã soát bằng mắt phần chữ đọc từ đề pilot. Worker giờ chỉ chạy trên máy Mac chip Apple đã cài MinerU.
- Đáp án vừa sửa không bị lần lưu chậm của bước Câu hỏi đè lên (#237, #255, #260): PR #256, #262. Reviewer chạy các chuỗi thao tác ngẫu nhiên: bản cũ sai 33/178, bản mới sai 7/180, không chuỗi nào sai ở bản mới mà đúng ở bản cũ. Phần còn sót ở #261.
- Câu chọn nhiều đáp án gõ `A; C` bị chặn và có lời nhắc gõ `A, C` (#241): PR #264.

## Trôi

- Luật "không được kém hơn `main` ở bất kỳ chỗ nào" giúp quyết nhanh khi review.
- So bản cũ với bản mới bằng thao tác ngẫu nhiên tìm ra lỗi mà e2e viết tay không thấy.
- Hai bài kiểm lúc đạt lúc hỏng (#250, #259) được tìm ra nguyên nhân thật rồi mới sửa.

## Vướng

- Bốn PR #235, #240, #256, #262 bị Reviewer chặn vì lỗi nặng, dù e2e đều xanh.
- Riêng việc lưu chậm mất nhiều vòng nhất: mỗi lần thêm phần ghi nhớ ở trang lại sinh lỗi mới. Chuyển quyết định về máy chủ mới ổn.
- Chưa so trực tiếp được MinerU với PaddleOCR vì hàng đợi của PaddleOCR đầy suốt 3 giờ.
- Chưa thử đề scan 30 trang thật, và chưa thử lời nhắc về hình với Gemini trên nhiều đề.
- Chạy MinerU cùng lúc với bộ test làm máy quá tải và test hỏng nhầm.

## Sửa quy trình (đề xuất, chờ CEO duyệt)

1. Lỗi do lưu chậm hoặc mở nhiều tab thì sửa ở máy chủ, và phải có bài chạy thao tác ngẫu nhiên so với `main`.
2. Bốn đề xuất của `sprint-4.md` vẫn chờ, gấp nhất là chạy e2e trong CI (cần quyền `workflow`).
