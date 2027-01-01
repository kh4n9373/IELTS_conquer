# Retro Sprint 6

Hạn 2026-12-31, đóng 2027-01-02 (27/27 issue hoàn thành; `#359` tách ra backlog sau khi đo tốc độ MinerU).

## Mục tiêu: đạt

1. **App chạy trên máy chủ Linux có HTTPS, cài theo tài liệu**: `https://panxg.io.vn` chạy Docker Compose (`web`, `api`, `worker`, `db`, `minio`), có tự cập nhật mỗi 5 phút sau khi CI xanh trên `main` (`#272`, `#273`, `#315`, `#365`/PR `#374`).
2. **Sao lưu hằng đêm và đã thử khôi phục**: `backup.sh`, kéo về máy Mac và `restore-drill.sh` dựng lại trọn vẹn khớp số dòng DB + 10/10 file MinIO (`#275`/PR `#305`, kiểm lại trong `#278`).
3. **Học viên không thấy số liệu mẫu; Lời giải thích AI tắt được**: gỡ toàn bộ dữ liệu mẫu trên các màn học viên (`#277`), tách công tắc AI (`#276`).
4. **Log không chứa bài làm (`#130`), đề dài lưu được (`#223`)**: đã xác minh trong `smoke.sh` và quét log tổng duyệt `#278` (0 rò rỉ).
5. **Tổng duyệt trọn vòng trên máy chủ thật (`#278`)**: đạt 100% (0 lỗi P0–P3) trên bản `ed39c3f` — `smoke.sh` 20/20, toàn bộ luồng tạo lớp/đề/thi/nộp/tự nộp sau 1p+30s ân hạn/chiếm quyền thiết bị 2/restart API giữa lượt thi/công bố điểm + nhận xét + nguyên nhân lỗi/sửa đáp án chấm lại/AI tắt/sao lưu & khôi phục. CEO đã chốt đủ 5 quyết định "Trước khi mở" trên Notion.

## Làm thêm, CEO đã duyệt

- Máy chủ tự đọc đề PDF có lớp chữ (`#358`/PR `#361`), chuyển sang `gemini-3.5-flash-lite` và thêm bước gọi thử Gemini trong `smoke.sh` (`#362`/PR `#368`).
- Giáo viên nhập đáp án nháp từ file PDF hoặc `.docx` ở bước 3 (`#267`/PR `#369`), kết hợp bảo vệ đáp án chưa lưu / chặn duyệt nhầm (`#354`/PR `#357`).
- Sửa 4 test gắn cứng mốc ngày `2027-01-01` trên `main` (`#371`/PR `#372`).
- Tăng tốc bộ test backend bằng `pytest-xdist` + clone DB mẫu theo worker (`#370`/PR `#373`): `CI/backend` giảm từ ~12 phút xuống còn **3 phút 22 giây**.
- Chốt 32/32 quyết định thiết kế cho Sprint 7 kiểu Microsoft Teams (`#375`/PR `#376`).

## Trôi

- Tự cập nhật trên `VPS_2` kèm `smoke.sh` giúp đưa bản mới lên production gọn, không cần thao tác tay lặp lại.
- Tối ưu `pytest-xdist` rút ngắn thời gian chờ CI hơn 3,5 lần.
- Chuyển giao sang `agy` + kết nối MCP Notion giữ nhật ký và bảng quyết định đồng bộ xuyên suốt.

## Vướng

- Docker Compose 5.3.1 trên máy chủ thật lỗi với `replicas: 0` (khác Compose 2.33.1 trên Mac) → đã sửa bằng `profiles: ["worker"]` và thêm test giả lập 5.3.1 (`#365`/PR `#374`).
- 4 test gắn cứng ngày `2027-01-01` làm đỏ CI đúng ngày đầu năm → đã sửa sang thời gian tương đối (`#371`/PR `#372`).
- MinerU chạy bản scan trên VPS không GPU mất ~4 phút/trang ở chế độ chuẩn → tách `#359` ra khỏi Sprint 6 để không chặn mở lớp và Sprint 7.

## Sửa quy trình (đã áp dụng)

1. Builder chạy targeted tests + `ruff` + `mypy` + `e2e` luồng đụng tới ở local, để GitHub CI chạy trọn bộ `pytest` (tránh chạy full 2 lần).
2. Luôn tránh gắn cứng mốc ngày tương lai trong test (dùng `now() + interval`).
