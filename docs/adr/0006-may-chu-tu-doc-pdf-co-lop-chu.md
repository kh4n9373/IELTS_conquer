# Máy chủ tự đọc PDF có lớp chữ

Ngày 31/12/2026 CEO quyết định phần đọc đề chạy trên máy chủ, không phụ thuộc máy Mac, và phần chữ của đề giáo viên tải lên được gửi sang Gemini. File PDF không được gửi. Quyết định này thay phần "worker ở lại máy Mac" của [ADR 0005](0005-worker-o-may-mac-qua-ssh.md). Bản scan vẫn cần MinerU, nên vẫn cần worker ở máy Mac cho tới khi có issue riêng.

`compose.yml` có thêm `worker`, dùng chung image với API nên không có torch, và quay lại bản cũ thì worker cũng về bản cũ. Không có `GEMINI_API_KEY` thì worker có 0 bản chạy: cài và tự cập nhật vẫn xong bình thường, và `smoke.sh` nói đang thiếu gì.

Worker không có MinerU nói điều đó ngay lúc nhận việc (`app.ocr_claim` có thêm tham số `p_scans`), nên bản scan và file đáp án không bị nhận, không tốn lượt thử. Dạng hai tham số cũ được giữ cho worker ở máy Mac, cho bản đang chạy lúc cập nhật, và cho bản cũ khi quay lại.

Worker trên máy chủ dùng vai database riêng `npa_reader`, không dùng chung `npa_worker` với máy Mac: `worker.sh --setup` đổi mật khẩu của `npa_worker`, và `add-tunnel-user.sh --remove` xóa hẳn vai đó. Vai mới có ít quyền hơn: chỉ đọc file, không viết Lời giải thích. Nó nằm trong migration vì hàm mới đằng nào cũng cần một migration, và vai không có mật khẩu thì không ai vào được.

## Phương án khác

- **Nhận việc rồi trả lại khi là bản scan:** không cần migration, nhưng tốn lượt thử và worker nhận đi nhận lại cùng một file.
- **Image riêng cho worker:** thêm một image phải dựng và phải giữ cho lần quay lại, mà code giống hệt.
- **Đọc trong API:** bớt một container, nhưng API là một tiến trình duy nhất, và một file nặng sẽ làm chậm người đang thi.

## Hệ quả

- Bản này có migration, nên nếu nó hỏng thì máy chủ không tự quay lại. Quay lại bằng tay thì an toàn: migration chỉ thêm, không sửa hay xóa dữ liệu.
- Mỗi lần thay bản, worker có tối đa 2 phút để đọc nốt file. Quá 2 phút thì file đó tốn một lượt thử và được đọc lại sau khoảng 15 phút.
- Ai chiếm được container của worker thì đọc, sửa được đề của mọi giáo viên và có mọi quyền trên kho file, như với worker ở máy Mac.
